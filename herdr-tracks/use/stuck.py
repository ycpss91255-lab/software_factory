import glob
import hashlib
import json
import os
import re
import subprocess

import approvals
import herdr_drive
import herdr_space
import round_restart
import team_layout

STUCK_STATE = "疑似卡住"
APPROVAL_STATE = "疑似卡住（核准提示）"
SCREEN_LINES = 40
DEFAULT_STUCK_AFTER = {"lead": 2400, "builder": 1800, "tester": 1200, "review": 1200, "default": 1800}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
_SPIN = re.compile(r"[⠀-⣿✻✶✳✢✽✺✹✸✷·•◐◓◑◒◴◵◶◷⏺●○◉◌|/\\\-*]+(?=\s)")
_CURSOR = re.compile(r"[\s█▌▐▏▎▍▋▊▉▇▆▅▄▃▂▁■□▮▯_|]+$")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp][Mm])?\b")
_DUR = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|secs?|seconds?|s|mins?|minutes?|m|hrs?|hours?|h)\b")
_DUR_RUN = re.compile(r"<d>(?:\s*<d>)+")


def role_of(name):
    name = re.sub(r"^[a-z0-9_][a-z0-9_-]{0,4}-(i\d+)-", r"\1-role-", name or "")
    parts = name.split("-", 2)
    rest = parts[2] if len(parts) == 3 and parts[0][:1] == "i" else ""
    if rest.startswith("review"):
        return "review"
    if re.fullmatch(r"test-writer(?:-r\d+)?", rest):
        return "tester"
    head = rest.split("-")[0]
    return head if head in DEFAULT_STUCK_AFTER else "default"


def limits(overrides=None):
    out = dict(DEFAULT_STUCK_AFTER)
    out.update(overrides or {})
    return out


def parse_limit(spec):
    role, sep, sec = (spec or "").partition("=")
    role = role.strip()
    if not sep or role not in DEFAULT_STUCK_AFTER or not sec.strip().isdigit() or int(sec) <= 0:
        raise ValueError(f"--stuck-after 應為 <角色>=<正整數秒>，角色為 {'、'.join(DEFAULT_STUCK_AFTER)}：{spec!r}")
    return role, int(sec)


def normalize(text):
    out = []
    for ln in herdr_drive.redact(_ANSI.sub("", text or "")).splitlines():
        ln = _ISO.sub("<t>", ln)
        ln = _CLOCK.sub("<t>", ln)
        ln = _DUR_RUN.sub("<d>", _DUR.sub("<d>", ln))
        ln = _SPIN.sub("", ln)
        ln = _CURSOR.sub("", ln)
        ln = " ".join(ln.split())
        if ln:
            out.append(ln)
    return out


def screen_hash(text, lines=SCREEN_LINES):
    return hashlib.sha256("\n".join(normalize(text)[-lines:]).encode("utf-8")).hexdigest()


def _h(machine, argv):
    return (["--machine", machine] if machine else []) + list(argv)


def _git_commit_ts(path):
    try:
        p = subprocess.run(["git", "-C", path, "log", "-1", "--format=%ct"], capture_output=True, text=True, timeout=10)
    except (OSError, subprocess.SubprocessError):
        return None
    out = p.stdout.strip()
    return int(out) if p.returncode == 0 and out.isdigit() else None


def commit_marker(ws, n, git=None):
    if not ws:
        return None
    git = git or _git_commit_ts
    stamps = [git(d) for d in sorted(glob.glob(os.path.join(ws, "worktree", str(n), "*"))) if os.path.isdir(d)]
    stamps = [s for s in stamps if s is not None]
    return max(stamps) if stamps else None


def handoff_marker(box, n):
    if not box:
        return None
    items = []
    for p in sorted(glob.glob(os.path.join(box, herdr_space.prefix(herdr_space.box_code(box), n) + "*.result.json"))):
        try:
            items.append(f"{os.path.basename(p)}:{os.stat(p).st_mtime_ns}")
        except OSError:
            continue
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest() if items else None


def observe(n, run, machine=None, ws=None, box=None, git=None, lines=SCREEN_LINES):
    agents = None
    try:
        rc, out = run(_h(machine, ["agent", "list"]))
        listed = json.loads(out)["result"]["agents"] if rc == 0 else None
    except Exception:  # noqa: BLE001
        listed = None
    if listed is not None:
        agents = {}
        for a in listed:
            name = a.get("name") or ""
            if not a.get("pane_id"):
                continue
            if herdr_space.code_for(ws) or herdr_space.box_code(box):
                if not team_layout.registered(box or os.path.join(ws, ".box"), n, a):
                    continue
            elif not name.startswith(f"i{n}-"):
                continue
            try:
                rc, text = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "visible"]))
                if rc != 0 or not (text or "").strip():
                    rc, text = run(_h(machine, ["pane", "read", a["pane_id"], "--source", "recent-unwrapped",
                                                "--lines", str(lines)]))
            except Exception:  # noqa: BLE001
                continue
            if rc != 0:
                continue
            text = herdr_drive.redact(herdr_drive.strip_input_box(text or ""))
            agents[name] = {"role": role_of(name), "hash": screen_hash(text, lines),
                            "approval": a.get("agent_status") != "working"
                            and approvals.parse_prompt(text, a.get("kind")) is not None}
    obs = {"agents": agents, "commit": commit_marker(ws, n, git), "handoff": handoff_marker(box, n)}
    if box:
        until = round_restart.read_state(box, n).get("quota_until")
        if type(until) in (int, float) and until > 0:
            obs["quota_until"] = until
    return obs


def evaluate(prev, obs, now, lim):
    prev = dict(prev or {})
    agents = obs.get("agents")
    if not agents:
        return prev, None
    first = "agents" not in prev
    shared_moved = not first and any(obs.get(k) is not None and obs.get(k) != prev.get(k) for k in ("commit", "handoff"))
    old = prev.get("agents") or {}
    probe = {"agents": {}, "notified": prev.get("notified"), "progress": prev.get("progress", now)}
    for k in ("commit", "handoff"):
        probe[k] = obs[k] if obs.get(k) is not None else prev.get(k)
    stuck, on_prompt = [], []
    progressed = shared_moved
    for name, a in agents.items():
        o = old.get(name)
        moved = shared_moved or o is None or o.get("hash") != a["hash"]
        if moved and not first:
            progressed = True
        since = now if moved else o.get("since", now)
        if a["role"] == "lead" and not a.get("approval"):
            until = obs.get("quota_until", 0)
            if until > now:
                probe["agents"][name] = {"hash": a["hash"], "since": until}
                continue
            since = max(min(since, now), until)
        probe["agents"][name] = {"hash": a["hash"], "since": since}
        threshold = lim.get(a["role"], lim["default"])
        if a.get("approval"):
            threshold = lim.get("approval", threshold)
        try:
            over = float(now) - float(since) > threshold
        except (TypeError, ValueError):
            over = False
        if over:
            stuck.append(name)
            if a.get("approval"):
                on_prompt.append(name)
    if progressed:
        probe["notified"], probe["progress"] = None, now
    if on_prompt:
        return probe, APPROVAL_STATE
    if len(stuck) == len(agents):
        return probe, STUCK_STATE
    return probe, None
