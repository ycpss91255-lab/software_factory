import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

_SHARED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)
import role_chain  # noqa: E402
import herdr_space  # noqa: E402
import tool_paths  # noqa: E402

AGENTS = role_chain.AGENTS

DEFAULT_ROLES = {
    "coding": "codex",
    "supervise": "claude",
    "review": "claude",
    "triage": "claude",
    "research": "agy",
}


VENDOR = role_chain.VENDOR
ALIASES = role_chain.ALIASES


def canonical_agent(role, agent):
    if not isinstance(agent, str):
        raise ValueError(f"角色 {role} 的 agent 必須是字串，目前是 {type(agent).__name__}；可用：{', '.join(AGENTS)}")
    key = agent.strip().lower()
    key = ALIASES.get(key, key)
    if key not in AGENTS:
        raise ValueError(f"角色 {role} 的 agent {agent!r} 不支援；可用：{', '.join(AGENTS)}")
    return key


def load_roles(cfg):
    given = (cfg or {}).get("roles", {})
    roles = dict(DEFAULT_ROLES)
    for role, agent in given.items():
        if role == role_chain.OVERRIDE_KEY:
            raise ValueError(FLAG_REFUSED)
        if role in role_chain.CHAIN_KEYS:
            continue
        if role not in DEFAULT_ROLES:
            raise ValueError(f"未知的角色 {role!r}；可用角色：{', '.join((*DEFAULT_ROLES, *role_chain.CHAIN_KEYS))}")
        roles[role] = canonical_agent(role, agent)
    check_session_cli(cfg, roles)
    return roles


CHAIN_KEYS = role_chain.CHAIN_KEYS


def _chain_writers(value):
    if not isinstance(value, list) or not value:
        raise ValueError(f"[roles] test_writers 必須是 1 位以上的 agent 清單（依序），目前是 {value!r}；可用：{', '.join(AGENTS)}")
    out = [canonical_agent("test_writers", v) for v in value]
    if len(set(out)) != len(out):
        raise ValueError(f"[roles] test_writers 不得重複同一個 agent：{value!r}")
    return out


def load_chain(cfg, ws=None):
    given = (cfg or {}).get("roles", {}) or {}
    base = load_roles(cfg)
    out = {}
    for key in CHAIN_KEYS:
        if key in given:
            v = given[key]
            out[key] = _chain_writers(v) if key == "test_writers" else canonical_agent(key, v)
        elif key in role_chain.LEGACY_SOURCE:
            out[key] = base[role_chain.LEGACY_SOURCE[key]]
        else:
            d = role_chain.DEFAULT_CHAIN[key]
            out[key] = list(d) if key == "test_writers" else d
    if ws:
        for key in CHAIN_KEYS:
            state, value, path = role_chain.read_chain_record(ws, key)
            if state == "absent":
                continue
            if state == "bad":
                raise ValueError(f"init 記錄的 {key} 不合法（{path}）；請使用者刪除該檔後在終端機重跑 init：{INIT_COMMAND}")
            if key in given and value != out[key]:
                raise ValueError(f"[roles] {key} = {out[key]!r} 與 init 記錄 {value!r}（{path}）不同；不猜哪個對，"
                                 f"請使用者擇一：移除設定檔的 {key}，或刪除該記錄後在終端機重跑 init：{INIT_COMMAND}")
            out[key] = value
    return out


SESSION_CLI = "claude"
COORDINATOR_KEYS = ("name", "cli")
_SESSION_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ISSUE_AGENT = re.compile(r"^i\d+(?:$|[^A-Za-z])")


def _coordinator_table(cfg):
    t = (cfg or {}).get("coordinator")
    if t is None:
        return {}
    if not isinstance(t, dict):
        raise ValueError("[coordinator] 必須是表格（name、cli）")
    bad = [k for k in t if k not in COORDINATOR_KEYS]
    if bad:
        raise ValueError(f"[coordinator] 有未知的鍵 {', '.join(map(repr, bad))}；可用：{', '.join(COORDINATOR_KEYS)}")
    return t


def check_session_cli(cfg, roles=None):
    lead_cli = (roles or {}).get("supervise", DEFAULT_ROLES["supervise"])
    why = ("lead 與 coordinator 以 Claude Code 的 session message 溝通（接收端標示為 agent 訊息，與使用者輸入分得開），"
           "目前只有 claude 支援（#380，暫定；日後支援其他 CLI 再放寬）")
    if lead_cli != SESSION_CLI:
        raise ValueError(f"lead 的 CLI（[roles] supervise）必須是 {SESSION_CLI}，目前是 {lead_cli!r}：{why}")
    cli = _coordinator_table(cfg).get("cli", SESSION_CLI)
    if canonical_agent("coordinator", cli) != SESSION_CLI:
        raise ValueError(f"coordinator 的 CLI（[coordinator] cli）必須是 {SESSION_CLI}，目前是 {cli!r}：{why}")


def validate_session_name(name):
    if not isinstance(name, str) or not _SESSION_NAME.match(name):
        raise ValueError(f"[coordinator] name 不合法：{name!r}（英數開頭，只能有英數與 . _ -，最多 64 字）")
    if _ISSUE_AGENT.match(name):
        raise ValueError(f"[coordinator] name 不得以 i<編號> 開頭：{name!r} 會被視為 issue team 的 agent")
    return name


COORDINATOR_REQUIRED = ("設定缺少 [coordinator] name：coordinator 以 claude -n <name> 啟動，lead 的 session message 送到這個名稱；"
                        "不猜預設名稱（猜錯會送到不存在的 session，#380）")


def _workspace_coordinator(ws):
    code = herdr_space.code_for(ws)
    return f"{code}-coordinator" if code else None


def coordinator_name_warning(cfg, ws):
    table = (cfg or {}).get("coordinator")
    if isinstance(table, dict) and "name" in table:
        expected = _workspace_coordinator(ws)
        if expected and table["name"] != expected:
            return (f"[coordinator] name = {table['name']!r} 與工作區指定的 {expected} 不一致，"
                    f"請移除 name 或改為 {expected}，並以 claude -n {expected} 啟動")


def coordinator_session(cfg, ws=None):
    expected = _workspace_coordinator(ws)
    if expected:
        return expected
    name = _coordinator_table(cfg).get("name")
    return None if name is None else validate_session_name(name)


def require_coordinator(name):
    if isinstance(name, str) and re.fullmatch("[a-z0-9]{1,5}-coordinator", name):
        return name
    if not name:
        raise ValueError(COORDINATOR_REQUIRED)
    return validate_session_name(name)


def check_chain_vendor(cfg, ws=None):
    kinds, chain = assignments(cfg, ws)
    return violations(kinds["coding"], chain)


def violations(coding, chain):
    builder = VENDOR[coding]
    out = []
    if VENDOR[chain["final_review"]] == builder:
        out.append(("final_review", "coding", builder))
    if all(VENDOR[w] == builder for w in chain["test_writers"]):
        out.append(("test_writers", "coding", builder))
    return out


INIT_COMMAND = f"python3 -I {tool_paths.init_tool('init.py')} --ws <ws> --config <設定檔>"


FLAG_REFUSED = ("設定檔不得寫 [roles] allow_same_vendor：同廠牌例外只由使用者經 init 在終端機確認的記錄"
                "（<ws>/.herdr-tracks/settings/allow_same_vendor.json）表達，設定檔旗標永遠不能開啟它，agent 不得自行設定；"
                f"請移除該鍵，需要例外時請使用者在終端機執行 {INIT_COMMAND}")


def violation_ids(cfg, ws=None):
    return sorted(f"{a}≠{b}" for a, b, _ in check_chain_vendor(cfg, ws))


def same_vendor_override(cfg, ws=None):
    load_roles(cfg)
    if not ws or not violation_ids(cfg, ws):
        return None
    state, rec = role_chain.read_override(ws)
    if state == "absent":
        return None
    if state == "bad":
        raise ValueError(f"init 的同廠牌確認記錄 {rec} 損壞或格式不符；請使用者刪除該記錄後在終端機重跑 init：{INIT_COMMAND}")
    return rec["reason"]


def vendor_warnings(cfg, ws=None):
    reason = same_vendor_override(cfg, ws)
    if reason is None:
        return []
    hits = check_chain_vendor(cfg, ws)
    return [f"{a}≠{b} 未分離（都是 {v}）：使用者經 init 明確允許同廠牌，原因：{reason}" for a, b, v in hits]


def kind_for(role, roles):
    if role not in roles:
        raise ValueError(f"未知的角色 {role!r}；可用角色：{', '.join(roles)}")
    return roles[role]


AGENT_SETTING_ROLES = tuple(DEFAULT_ROLES) + ("tester",)
_KIND_ROLE_FALLBACK = {"tester": "review"}


def load_agent_settings(cfg):
    import sys
    given = (cfg or {}).get("agents", {}) or {}
    unused = [r for r in given if r not in AGENT_SETTING_ROLES]
    if unused:
        print(f"警告：設定檔 [agents] 有沒有程式使用的角色 {', '.join(map(repr, unused))}，已忽略；"
              f"可用角色：{', '.join(AGENT_SETTING_ROLES)}", file=sys.stderr)
    out = {}
    for role in AGENT_SETTING_ROLES:
        one = given.get(role, {}) or {}
        cur = {}
        for key in ("model", "effort"):
            v = one.get(key)
            if v is not None and not isinstance(v, str):
                raise ValueError(f"[agents.{role}] {key} 必須是字串，目前是 {type(v).__name__}")
            cur[key] = v or None
        out[role] = cur
    return out


def settings_for(cfg):
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from herdr_drive import settings_args
    kinds = load_roles(cfg)
    out = {}
    for role, st in load_agent_settings(cfg).items():
        kind = kinds[_KIND_ROLE_FALLBACK.get(role, role)]
        try:
            args = settings_args(kind, st["model"], st["effort"])
        except ValueError as e:
            raise ValueError(f"角色 {role}：{e}") from None
        out[role] = {"kind": kind, "model": st["model"], "effort": st["effort"], "args": args}
    return out


DEFAULT_LANGUAGE = "zh-TW"


def _valid_tag(tag):
    import re
    return isinstance(tag, str) and re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]+)*", tag) is not None


def load_language(cfg):
    given = (cfg or {}).get("language", {}) or {}
    default = given.get("default", DEFAULT_LANGUAGE)
    if not _valid_tag(default):
        raise ValueError(f"[language] default {default!r} 不是合法的語言代碼（例：zh-TW、en）")
    external = given.get("external") or default
    if not _valid_tag(external):
        raise ValueError(f"[language] external {external!r} 不是合法的語言代碼（例：zh-TW、en）")
    owners = given.get("internal_owners", [])
    if not isinstance(owners, list) or not all(isinstance(o, str) for o in owners):
        raise ValueError("[language] internal_owners 必須是字串清單")
    return {"default": default, "external": external, "internal_owners": list(owners)}


def effective_language(cfg, repo=None):
    lang = load_language(cfg)
    owner = (repo or "").split("/")[0]
    if lang["internal_owners"] and owner and owner not in lang["internal_owners"]:
        return lang["external"]
    return lang["default"]


ACCOUNT_ROLES = ("admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher",
                 "test_writer", "acceptance", "final_reviewer")
FALLBACK_TO_SUPERVISOR = ("reviewer", "researcher")
DEFAULT_SEPARATION = (("builder", "tester"), ("builder", "reviewer"), ("builder", "supervisor"),
                      ("builder", "lead"), ("lead", "reviewer"),
                      ("builder", "test_writer"), ("builder", "acceptance"), ("builder", "final_reviewer"),
                      ("lead", "final_reviewer"))


def resolve_accounts(cfg):
    given = ((cfg or {}).get("forge") or {}).get("accounts", {})
    for role in given:
        if role not in ACCOUNT_ROLES:
            raise ValueError(f"未知的帳號角色 {role!r}；可用角色：{', '.join(ACCOUNT_ROLES)}")
    out = dict(given)
    if "supervisor" in given and "lead" not in given:
        out["lead"] = given["supervisor"]
    if "supervisor" in given:
        for role in FALLBACK_TO_SUPERVISOR:
            out.setdefault(role, given["supervisor"])
    return out


def separation_pairs(cfg):
    given = ((cfg or {}).get("forge") or {}).get("separation")
    pairs = list(DEFAULT_SEPARATION)
    if given is not None:
        if not isinstance(given, list):
            raise ValueError("[forge] separation 必須是 [[角色A, 角色B], …] 的清單")
        for p in given:
            if not (isinstance(p, list) and len(p) == 2 and all(isinstance(x, str) for x in p)):
                raise ValueError(f"[forge] separation 的每一項必須是兩個角色名稱：{p!r}")
            a, b = (x.strip().lower() for x in p)
            for r in (a, b):
                if r not in ACCOUNT_ROLES:
                    raise ValueError(f"[forge] separation 有未知的角色 {r!r}；可用角色：{', '.join(ACCOUNT_ROLES)}")
            if a == b:
                raise ValueError(f"[forge] separation 不能把角色 {a!r} 和自己配對")
            pairs.append((a, b))
    out, seen = [], set()
    for a, b in pairs:
        if frozenset((a, b)) not in seen:
            seen.add(frozenset((a, b)))
            out.append((a, b))
    return out


def check_separation(cfg):
    pairs = separation_pairs(cfg)
    accts = resolve_accounts(cfg)
    out = []
    for a, b in pairs:
        if a in accts and b in accts and str(accts[a]).casefold() == str(accts[b]).casefold():
            out.append((a, b, accts[a]))
    return out


SWITCH_ORDER = ("codex", "claude", "agy")
SWITCH_RESERVE = {"codex": 10, "claude": 5, "agy": 15}


def default_policy(preferred=None):
    priority = {}
    complete = preferred is None or all(key in preferred for key in CHAIN_KEYS)
    for key in (*CHAIN_KEYS, "coding", "research") if complete else ():
        first = (preferred or {}).get(key) or []
        first = first if isinstance(first, (list, tuple)) else [first]
        priority[key] = list(dict.fromkeys([*first, *SWITCH_ORDER]))
    return dict(priority=priority, reserve=dict(SWITCH_RESERVE), allow_unknown=["agy"], builtin=True)


def policy(ws, preferred=None):
    path = Path(ws, ".herdr-tracks/settings/role_switch.json")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return default_policy(preferred)
    if not isinstance(record, dict) or record.get("key") != "role_switch" or not isinstance(record.get("value"), dict):
        raise ValueError("請使用者重新確認切換規則")
    rules = role_chain.switch_policy(record["value"])
    if not rules.get("enabled", True):
        return None
    return rules if "priority" in rules else default_policy(preferred)


def switching(ws):
    try:
        record = json.loads(Path(ws, ".herdr-tracks/settings/role_switch.json").read_text(encoding="utf-8"))
        return record["value"].get("enabled", True) is not False
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return True


def journal(ws):
    return Path(ws, ".herdr-tracks/role-switch.jsonl")


@contextmanager
def locked_journal(ws):
    import fcntl
    journal(ws).parent.mkdir(parents=True, exist_ok=True)
    with journal(ws).with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def init_versions(ws):
    versions = {}
    for key, setting in role_chain.SETTING_KEYS.items():
        try:
            versions[key] = os.stat(role_chain.setting_path(ws, setting)).st_mtime_ns
        except FileNotFoundError:
            versions[key] = None
    return versions


def last_switch(ws, issue=None, *, latest=False):
    path = journal(ws)
    if path.exists():
        for line in reversed(path.read_text(encoding="utf-8").splitlines()):
            row = json.loads(line)
            if not isinstance(row, dict):
                raise ValueError("角色切換紀錄損壞")
            if "current" in row and (latest or row.get("issue") == issue):
                if not isinstance(row["current"], dict):
                    raise ValueError("角色切換紀錄損壞")
                if "init_versions" in row:
                    for key, version in init_versions(ws).items():
                        if row["init_versions"].get(key) != version:
                            row["current"].pop(key, None)
                            row.get("pins", {}).pop(key, None)
                            if key in (row.get("previous") or {}):
                                row.pop("previous")
                return row
    return {}


def switches_since(ws, issue, stamp=None):
    path = journal(ws)
    groups = {}
    for line in path.read_text(encoding="utf-8").splitlines() if path.exists() else ():
        row = json.loads(line)
        if row.get("issue") != issue:
            continue
        if row["old"] != row["new"]:
            groups.setdefault(row["time"], []).append(row)
    times = list(groups)
    return [groups[time] for time in (times[times.index(stamp) + 1:] if stamp in groups else times)]


def record_switch(ws, before, changes, reason, quota, **metadata):
    metadata["init_versions"] = init_versions(ws)
    path = journal(ws)
    prior = path.read_bytes() if path.exists() else b""
    stamp = datetime.now(timezone.utc).isoformat()
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as stream:
        try:
            stream.write(prior)
            for key, value in changes.items():
                row = dict(time=stamp, role=key, old=before[key], new=value, reason=reason, quota=quota, **metadata)
                stream.write((json.dumps(row, ensure_ascii=False) + "\n").encode())
            stream.close()
            os.replace(stream.name, path)
        finally:
            Path(stream.name).unlink(missing_ok=True)


def review_warning(coding, review):
    if VENDOR[coding] == VENDOR[review]:
        return [f"code_review 與 coding 同廠牌（{coding}）"]
    return []


def switch(argv):
    role = os.environ.get("HERDR_TRACKS_ROLE")
    if role != "coordinator" and (role or os.environ.get("HERDR_TRACKS_AGENT") or os.environ.get("HERDR_TRACKS_ISSUE")):
        raise ValueError("只有 coordinator 可以切換或還原角色")
    parser = argparse.ArgumentParser()
    for flag in ("ws", "config", "reason", "quota"):
        parser.add_argument("--" + flag, required=True)
    if argv[0] == "switch":
        parser.add_argument("--changes", required=True)
    else:
        parser.add_argument("--issue", type=int)
    args = parser.parse_args(argv[1:])
    ws = args.ws
    rules = policy(ws)
    quota = json.loads(args.quota)
    if not rules or not args.reason.strip() or not isinstance(quota, dict):
        raise ValueError("缺少使用者同意、原因或額度")
    if any(k not in AGENTS or not role_chain.percent(v) for k, v in quota.items()):
        raise ValueError("額度格式錯誤")
    with locked_journal(ws):
        with open(args.config, "rb") as stream:
            cfg = tomllib.load(stream)
            resolved = resolve_all(cfg, ws)
        before = dict(resolved["chain"], coding=resolved["roles"]["coding"])
        last = {} if argv[0] == "switch" else last_switch(ws, args.issue, latest=args.issue is None)
        issue = last.get("issue")
        if issue is not None:
            before.update(last["current"])
        changes = json.loads(args.changes) if argv[0] == "switch" else last.get("previous")
        if not isinstance(changes, dict) or not changes or changes.keys() - before.keys():
            raise ValueError("缺少有效的切換內容或還原紀錄")
        base = dict(load_chain(cfg, ws), coding=load_roles(cfg)["coding"])
        for key, value in changes.items():
            names = _chain_writers(value) if key == "test_writers" else [value]
            if key == "test_writers":
                configured = key in cfg.get("roles", {}) or role_chain.read_chain_record(ws, key)[0] == "ok"
                if configured and len(names) != len(base[key]):
                    raise ValueError("test_writers 人數必須符合使用者設定")
                changes[key] = names
            for name in names:
                if name not in rules["priority"].get(key, []) or quota.get(name, -1) <= rules["reserve"][name]:
                    raise ValueError(f"{key} 超出使用者同意範圍或額度不足")
        after = before | changes
        hits = violations(after["coding"], after)
        if hits:
            raise ValueError(f"違反角色分工 {hits}")
        metadata = {}
        if issue is None:
            current = {k: v for k, v in after.items() if base[k] != v}
            pins = last_switch(ws).get("pins", {})
            if argv[0] == "switch":
                pins.update(changes)
            else:
                for key in changes:
                    pins.pop(key, None)
            metadata["pins"] = pins
        else:
            current = last["current"] | changes
        record_switch(ws, before, changes, args.reason, quota,
                      current=current, previous={k: before[k] for k in changes}, issue=issue, **metadata)
    print(json.dumps(dict(roles=after, warnings=review_warning(after["coding"], after["code_review"])), ensure_ascii=False))
    return 0


def assignments(cfg, ws=None):
    kinds = load_roles(cfg)
    chain = load_chain(cfg, ws)
    changes = last_switch(ws).get("current", {}) if ws else {}
    for key, value in changes.items():
        if key == "coding":
            kinds[key] = canonical_agent(key, value)
        elif key in CHAIN_KEYS:
            chain[key] = _chain_writers(value) if key == "test_writers" else canonical_agent(key, value)
        else:
            raise ValueError("角色切換紀錄損壞")
    return kinds, chain


def resolve_all(cfg, ws=None):
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    from herdr_drive import start_args
    check = ((cfg or {}).get("forge") or {}).get("full_suite_ci_check", "")
    if not isinstance(check, str) or len(check.splitlines()) > 1:
        raise ValueError("forge.full_suite_ci_check 必須是單行 CI 檢查名稱")
    ci_account = ((cfg or {}).get("forge") or {}).get("full_suite_ci_account")
    if ci_account is not None and (not isinstance(ci_account, str) or not ci_account.strip()):
        raise ValueError("forge.full_suite_ci_account 必須是 CI 建立者帳號")
    kinds, chain = assignments(cfg, ws)
    hits = violations(kinds["coding"], chain)
    warnings = vendor_warnings(cfg, ws) if hits else []
    if not hits:
        warnings.extend(review_warning(kinds["coding"], chain["code_review"]))
    return {
        "full_suite_ci_account": ci_account.strip() if ci_account else None,
        "full_suite_ci_check": check.strip(),
        "test": (cfg or {}).get("test", {}),
        "roles": kinds,
        "coordinator": coordinator_session(cfg, ws),
        "accounts": resolve_accounts(cfg),
        "separation_violations": [list(v) for v in check_separation(cfg)],
        "chain": chain,
        "chain_vendor_violations": [list(v) for v in hits],
        "same_vendor_override": same_vendor_override(cfg, ws) if hits else None,
        "vendor_warnings": warnings,
        "start_args": {k: start_args(k, "{name}") for k in AGENTS},
        "agent_settings": settings_for(cfg),
        "language": effective_language(cfg, ((cfg or {}).get("forge") or {}).get("repo")),
    }


class NoCandidate(Exception):
    def __init__(self, key, stats):
        super().__init__(f"{key} 沒有符合週額度、登入、核准與分工規則的人選")
        self.stats = stats


def _weekly_sample(used, reset, now, recorded_at):
    if not role_chain.percent(used) or type(reset) not in (int, float) or reset <= 0:
        return dict(remaining=None)
    return dict(remaining=100 if reset <= now else 100 - used, recorded_at=recorded_at, reset_at=reset)


def _codex_weekly(home, now):
    path = max((home / ".codex/sessions").rglob("*.jsonl"), key=lambda p: p.stat().st_mtime_ns)
    primary = None
    with path.open("rb") as stream:
        modified = os.fstat(stream.fileno()).st_mtime
        for line in stream:
            if b'"rate_limits"' not in line:
                continue
            try:
                event = json.loads(line)
                value = event["payload"]["rate_limits"]["primary"]
            except (KeyError, TypeError, ValueError):
                continue
            if isinstance(value, dict):
                primary = value
                stamp = event.get("timestamp", modified)
    if primary and primary.get("window_minutes") == 10080:
        if isinstance(stamp, str):
            try:
                stamp = datetime.fromisoformat(stamp).timestamp()
            except (ValueError, OverflowError, OSError):
                stamp = None
        return _weekly_sample(primary.get("used_percent"), primary.get("resets_at"), now, stamp)


def _claude_weekly(home, now):
    path = max((home / ".cache/ccstatusline").glob("usage-*.json"), key=lambda p: p.stat().st_mtime_ns)
    if now - path.stat().st_mtime > 86400:
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    reset = data["weeklyResetAt"]
    if isinstance(reset, str):
        reset = datetime.fromisoformat(reset).timestamp()
    return _weekly_sample(data["weeklyUsage"], reset, now, path.stat().st_mtime)


def _quota_limit(kind, box, now, sample):
    try:
        with (box / f"quota-{kind}.json").open(encoding="utf-8") as stream:
            reset = json.load(stream)["reset_at"]
            exhausted = os.fstat(stream.fileno()).st_mtime
    except FileNotFoundError:
        return None
    except (OSError, ValueError, KeyError, TypeError):
        return dict(limited=True)
    if reset is None:
        stamp = sample.get("recorded_at")
        weekly_reset = sample.get("reset_at")
        remaining = sample.get("remaining")
        if type(weekly_reset) in (int, float) and exhausted < weekly_reset <= now:
            return dict(remaining=100)
        if (type(stamp) in (int, float) and exhausted < stamp <= now
                and role_chain.percent(remaining) and remaining > 0):
            return None
        if now - exhausted >= 3600:
            return None
        return dict(remaining=0, limited=True)
    if type(reset) in (int, float) and reset > now:
        return dict(remaining=0, limited=True)
    return None


def _local_quota(kind, now):
    try:
        if kind == "codex":
            return _codex_weekly(Path.home(), now) or dict(remaining=None)
        if kind == "claude":
            return _claude_weekly(Path.home(), now) or dict(remaining=None)
    except (OSError, ValueError, KeyError, TypeError, OverflowError):
        pass
    return dict(remaining=None)


def _logged_in(kind, box, now):
    executable = shutil.which(kind)
    if not executable:
        return False
    marker = box / f"login-required-{kind}"
    try:
        age = now - marker.stat().st_mtime
    except FileNotFoundError:
        return True
    query = {"codex": ["login", "status"], "claude": ["auth", "status"]}.get(kind)
    if query and os.path.getsize(executable):
        try:
            result = subprocess.run([executable, *query], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=5)
        except (OSError, subprocess.TimeoutExpired):
            return False
        if result.returncode:
            return False
    elif age < 3600:
        return False
    marker.unlink(missing_ok=True)
    return True


def _local_weekly(box):
    import approvals
    now = time.time()
    return {kind: dict(_local_quota(kind, now),
                       logged_in=_logged_in(kind, box, now),
                       approval=kind in approvals.APPROVE_KEY) for kind in AGENTS}


def weekly(ws, box=None):
    command = os.environ.get("HERDR_TRACKS_WEEKLY_QUOTA_COMMAND", "").strip()
    try:
        if command:
            result = subprocess.run(shlex.split(command), stdin=subprocess.DEVNULL, capture_output=True,
                                    timeout=15, check=True, encoding="utf-8")
            data = json.loads(result.stdout)
        else:
            try:
                data = json.loads(Path(ws, ".herdr-tracks/weekly-quota.json").read_text(encoding="utf-8"))
            except FileNotFoundError:
                data = _local_weekly(Path(box) if box else Path(ws, ".box"))
    except (ValueError, OSError, subprocess.SubprocessError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    stats = {k: data[k] if isinstance(data.get(k), dict) else {} for k in AGENTS}
    root = Path(box) if box else Path(ws, ".box")
    now = time.time()
    for kind, sample in stats.items():
        limit = _quota_limit(kind, root, now, sample)
        if limit:
            sample.update(limit)
        sample.pop("recorded_at", None)
        sample.pop("reset_at", None)
    return stats


def quota_recovered(previous, sample, allowed=(), quota_limited=()):
    return any(status != previous[name]
               and (previous[name].get("logged_in") is False
                    or role_chain.percent(status.get("remaining"))
                    or (name in allowed and name in quota_limited and not status.get("limited")))
               and status.get("logged_in") is True and status.get("approval") is True
               for name, status in sample.items())


def manual_choices(ws, rules, quota):
    if not last_switch(ws).get("pins"):
        return {}
    with locked_journal(ws):
        last = last_switch(ws)
        pins = last.get("pins", {})
        released = {}
        for role, value in list(pins.items()):
            names = value if isinstance(value, list) else [value]
            if any(name not in rules["priority"].get(role, [])
                   or (quota[name] is not None and quota[name] <= rules["reserve"][name]) for name in names):
                released[role] = pins.pop(role)
        if released:
            record_switch(ws, released, released, "額度或授權範圍不符，解除手動指定", quota,
                          current=last["current"], previous=last.get("previous"), pins=pins)
        return pins


def informed(rules, stats):
    return not rules.get("builtin") or any(
        status.get("limited") or role_chain.percent(status.get("remaining")) for status in stats.values())


def can_switch(ws, key=None, *, box=None, preferred=None):
    rules = policy(ws, preferred)
    return bool(rules and (key is None or key in rules["priority"]) and informed(rules, weekly(ws, box)))


def select_role(ws, issue, key, current, *, box=None, waiting=False, completed_writers=(), exhausted=(),
                blocked_logins=(), quota_limited=(), preferred=None):
    preferred = preferred or dict(current)
    rules = policy(ws, preferred)
    if not rules or key not in rules["priority"]:
        return {}
    selected = last_switch(ws, issue).get("current", {})
    if key in selected:
        current[key] = selected[key]
    stats = weekly(ws, box)
    known = informed(rules, stats)
    if not known and current[key] == preferred.get(key, current[key]):
        return {}
    for kind in exhausted:
        stats[kind] = dict(stats[kind], remaining=0, limited=True)
    quota = {k: s.get("remaining") if role_chain.percent(s.get("remaining")) else None for k, s in stats.items()}
    pins = manual_choices(ws, rules, quota)
    unknown = {}

    def can_resume(name):
        return not waiting or (name in blocked_logins and stats[name].get("logged_in") is True
                               and stats[name].get("approval") is True)

    def options(role):
        if role in pins:
            current[role] = pins[role]
        old = current[role]
        prior = old if isinstance(old, list) else [old]
        order = rules["priority"].get(role)
        if not order:
            return prior
        if role in pins:
            if any(stats[n].get("logged_in") is False or stats[n].get("approval") is False for n in prior):
                return []
            if any(quota[n] is None for n in prior):
                if any(quota[n] is None and not can_resume(n) for n in prior):
                    return []
                unknown[role] = prior
            return prior
        if not known:
            wanted = preferred.get(role, old)
            return [name for name in dict.fromkeys([*(wanted if isinstance(wanted, list) else [wanted]), *prior])
                    if quota[name] is None and stats[name].get("logged_in") is True
                    and stats[name].get("approval") is True]
        retained = [name for name in prior if can_resume(name) and quota[name] is None
                    and stats[name].get("logged_in") is not False and stats[name].get("approval") is not False]
        if retained:
            unknown[role] = retained
        available = []
        for name in order:
            status = stats[name]
            if name in retained or status.get("logged_in") is not True or status.get("approval") is not True:
                continue
            if quota[name] is None:
                released = name in quota_limited and not status.get("limited")
                if name in rules.get("allow_unknown", []) and (can_resume(name) or released):
                    available.append(name)
            elif quota[name] > rules["reserve"][name]:
                available.append(name)
        ahead = []
        if retained and old != preferred.get(role, old):
            limit = min((order.index(name) for name in retained if name in order), default=len(order))
            ahead = [name for name in order[:limit] if name in available and quota[name] is not None]
        return [*ahead, *retained, *(name for name in available if name not in ahead)]

    chosen = {}
    if key in ("coding", "test_writers"):
        finals = options("final_review")
        writers = options("test_writers") if key == "test_writers" else current["test_writers"]
        count = len((preferred if key == "test_writers" else current).get("test_writers") or writers)
        if completed_writers:
            writers = [*completed_writers, *(w for w in writers if w not in completed_writers)]
        best = None
        for builder in options("coding") if finals and writers else ():
            final = next((a for a in finals if a != builder), finals[0])
            team = writers[:count] if count > 1 else ([w for w in writers if w != builder] or writers)[:1]
            separated = (final != builder, any(w != builder for w in team), len(team))
            if best is None or separated > best:
                best = separated
                chosen = dict(coding=builder, final_review=final)
                if key == "test_writers":
                    chosen[key] = team
    else:
        names = options(key)
        if key == "final_review":
            names = [name for name in names if name != current["coding"]] or names
        if names:
            chosen[key] = names[0]
    if not chosen:
        if not known:
            return {}
        raise NoCandidate(key, stats)
    unknown = {k for k, names in unknown.items() if k in chosen
               and any(name in names for name in (chosen[k] if isinstance(chosen[k], list) else [chosen[k]]))}
    changes = {k: v for k, v in chosen.items() if current[k] != v or k in unknown}
    if changes:
        with locked_journal(ws):
            reason = ("依每週剩餘百分比、保留值、優先順序與分工規則選派" if known
                      else "用完標記已到期，優先換回設定的人選")
            if "final_review" in chosen and chosen["final_review"] == chosen.get("coding", current.get("coding")):
                reason += "，沒有不同家可用，寫程式與最後審查由同一家擔任"
            if unknown:
                reason += f"，{', '.join(sorted(unknown))} 額度未知，沿用目前角色"
            previous = {k: current[k] for k in changes if current[k] != changes[k]}
            metadata = {}
            if previous:
                prior = last_switch(ws, issue).get("current", {})
                metadata = dict(current=prior | {k: chosen[k] for k in previous}, previous=previous)
            record_switch(ws, current, changes, reason, quota, issue=issue, **metadata)
    return chosen


def main(argv=None):
    import json
    import sys
    import tomllib
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] in (["switch"], ["restore"]):
        try:
            return switch(argv)
        except (ValueError, OSError) as exc:
            print(f"請使用者處理：{exc}")
            return 2
    if argv[:1] in (["-h"], ["--help"]):
        print("用法：roles.py <config.toml> [--ws <ws>]")
        return 0
    if len(argv) == 3 and argv[1] == "--ws":
        ws = argv[2]
    elif len(argv) == 1:
        ws = None
    else:
        print(json.dumps({"error": "用法：roles.py <config.toml> [--ws <ws>]"}, ensure_ascii=False))
        return 2
    try:
        with open(argv[0], "rb") as f:
            out = resolve_all(tomllib.load(f), ws)
    except (ValueError, OSError, tomllib.TOMLDecodeError) as e:
        print(json.dumps({"error": str(e)}, ensure_ascii=False))
        return 2
    print(json.dumps(out, ensure_ascii=False))
    vendor = out["chain_vendor_violations"] and out["same_vendor_override"] is None
    return 1 if out["separation_violations"] or vendor else 0


if __name__ == "__main__":
    raise SystemExit(main())
