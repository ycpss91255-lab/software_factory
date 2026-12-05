"""以副作用判斷 issue team 是否卡住（#309）：不只看 herdr 狀態文字與更新時間。

比對三種副作用，任一有變化就算有進展：
  - 每個 `i<n>-` agent 的 pane 最後 N 行（經 redact 遮蔽、正規化後取雜湊；游標閃動、spinner、時鐘、經過時間不算變化）
  - `<ws>/worktree/<n>/*` 的最後 commit 時間（git log -1 --format=%ct）
  - `<box>/i<n>-*.result.json` 交接結果檔（agent 階段結束時寫，與交接留言同時；只看檔名與修改時間，不讀內容）
每個 agent 依角色有自己的 stuck-after 時限；所有 agent 都超過時限沒有進展 → 疑似卡住；
畫面停在核准提示的 agent 超過時限 → 疑似卡住（核准提示）。只讀不按鍵：herdr 只呼叫 agent list 與 pane read。
狀態表只存雜湊與時間，不存畫面文字。
"""
import glob
import hashlib
import json
import os
import re
import subprocess

import approvals
import herdr_drive

STUCK_STATE = "疑似卡住"
APPROVAL_STATE = "疑似卡住（核准提示）"
SCREEN_LINES = 40
# 預設 stuck-after 秒數（依角色）：lead 會長時間等待 builder 與 reviewer，給最長；builder 實作與跑測試次之
DEFAULT_STUCK_AFTER = {"lead": 2400, "builder": 1800, "tester": 1200, "review": 1200, "default": 1800}

_ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[@-_]")
_SPIN = re.compile(r"[⠀-⣿✻✶✳✢✽✺✹✸✷·•◐◓◑◒◴◵◶◷⏺●○◉◌|/\\\-*]+(?=\s)")
_CURSOR = re.compile(r"[\s█▌▐▏▎▍▋▊▉▇▆▅▄▃▂▁■□▮▯_|]+$")
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2})?(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)?")
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?(?:\s?[AaPp][Mm])?\b")
_DUR = re.compile(r"\b\d+(?:\.\d+)?\s?(?:ms|secs?|seconds?|s|mins?|minutes?|m|hrs?|hours?|h)\b")
_DUR_RUN = re.compile(r"<d>(?:\s*<d>)+")


def role_of(name):
    """`i<n>-<cli>-<角色>[-…]` → lead、builder、tester、review；其他回 default。"""
    parts = (name or "").split("-", 2)
    rest = parts[2] if len(parts) == 3 and parts[0][:1] == "i" else ""
    if rest.startswith("review"):
        return "review"
    head = rest.split("-")[0]
    return head if head in DEFAULT_STUCK_AFTER else "default"


def limits(overrides=None):
    out = dict(DEFAULT_STUCK_AFTER)
    out.update(overrides or {})
    return out


def parse_limit(spec):
    """`<角色>=<秒>` → (角色, 秒)；格式不對丟 ValueError。"""
    role, sep, sec = (spec or "").partition("=")
    role = role.strip()
    if not sep or role not in DEFAULT_STUCK_AFTER or not sec.strip().isdigit() or int(sec) <= 0:
        raise ValueError(f"--stuck-after 應為 <角色>=<正整數秒>，角色為 {'、'.join(DEFAULT_STUCK_AFTER)}：{spec!r}")
    return role, int(sec)


def normalize(text):
    """去掉不代表進展的變化：ANSI、spinner、行尾游標、時鐘、日期、經過時間、多餘空白與空行。"""
    out = []
    for ln in herdr_drive.redact(_ANSI.sub("", text or "")).splitlines():
        ln = _ISO.sub("<t>", ln)
        ln = _CLOCK.sub("<t>", ln)
        ln = _DUR_RUN.sub("<d>", _DUR.sub("<d>", ln))   # 「1m 47s」與「32s」同樣只是經過時間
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
    """`<ws>/worktree/<n>/*` 中最新的 commit 時間；沒有 ws、沒有 worktree 或讀不到回 None。"""
    if not ws:
        return None
    git = git or _git_commit_ts
    stamps = [git(d) for d in sorted(glob.glob(os.path.join(ws, "worktree", str(n), "*"))) if os.path.isdir(d)]
    stamps = [s for s in stamps if s is not None]
    return max(stamps) if stamps else None


def result_paths(box, n):
    """`<box>/out/i<n>-*/i<n>-*.result.json`（#351 起的位置）與舊位置 `<box>/i<n>-*.result.json`。"""
    if not box:
        return []
    return sorted(set(glob.glob(os.path.join(box, f"i{n}-*.result.json"))
                      + glob.glob(os.path.join(box, "out", f"i{n}-*", f"i{n}-*.result.json"))))


def handoff_marker(box, n):
    """交接結果檔（`result_paths`）的檔名與修改時間雜湊（不讀內容）；沒有 box 或沒有檔案回 None。"""
    if not box:
        return None
    items = []
    for p in result_paths(box, n):
        try:
            items.append(f"{os.path.basename(p)}:{os.stat(p).st_mtime_ns}")
        except OSError:
            continue
    return hashlib.sha256("\n".join(items).encode("utf-8")).hexdigest() if items else None


def observe(n, run, machine=None, ws=None, box=None, git=None, lines=SCREEN_LINES):
    """唯讀蒐集 issue n 的副作用；herdr 讀不到時 agents 為 None。畫面只留雜湊與是否為核准提示。"""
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
            if not name.startswith(f"i{n}-") or not a.get("pane_id"):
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
            text = herdr_drive.redact(text or "")
            agents[name] = {"role": role_of(name), "hash": screen_hash(text, lines),
                            "approval": approvals.parse_prompt(text) is not None}
    return {"agents": agents, "commit": commit_marker(ws, n, git), "handoff": handoff_marker(box, n)}


def evaluate(prev, obs, now, lim):
    """回傳 (新的 probe, 判定)；判定為 None（正常或無法判斷）、STUCK_STATE 或 APPROVAL_STATE。
    第一次觀察只建立基準；commit 或交接結果檔有變化時，所有 agent 的計時都重設。"""
    prev = dict(prev or {})
    agents = obs.get("agents")
    if not agents:   # herdr 讀不到或沒有 agent：無法判斷，不動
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
        if moved and not first:   # 畫面變了或新開了 agent：有進展
            progressed = True
        since = now if moved else o.get("since", now)
        probe["agents"][name] = {"hash": a["hash"], "since": since}
        try:
            over = float(now) - float(since) > lim.get(a["role"], lim["default"])
        except (TypeError, ValueError):
            over = False
        if over:
            stuck.append(name)
            if a.get("approval"):
                on_prompt.append(name)
    if progressed:   # 新的一段：之後再卡住會再通知一次
        probe["notified"], probe["progress"] = None, now
    if on_prompt:
        return probe, APPROVAL_STATE
    if len(stuck) == len(agents):
        return probe, STUCK_STATE
    return probe, None
