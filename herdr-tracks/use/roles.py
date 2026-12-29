import os
import re
import sys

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
    builder = VENDOR[load_roles(cfg)["coding"]]
    chain = load_chain(cfg, ws)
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
    current = violation_ids(cfg, ws)
    if not current or not ws:
        return None
    state, rec = role_chain.read_override(ws)
    if state == "absent":
        return None
    fix = f"請使用者刪除該記錄後在終端機重跑 init：{INIT_COMMAND}"
    if state == "bad":
        raise ValueError(f"init 的同廠牌確認記錄 {rec} 損壞或格式不符；{fix}")
    table = (cfg or {}).get("roles") or {}
    if rec["roles"] != role_chain.roles_fingerprint(table):
        raise ValueError(f"init 的同廠牌確認記錄屬於不同的 [roles] 設定（設定在確認後改過），不得沿用；{fix}")
    missing = [v for v in current if v not in rec["waive"]]
    if missing:
        raise ValueError(f"init 的同廠牌確認記錄只放行 {'、'.join(rec['waive'])}，沒有涵蓋目前的 {'、'.join(missing)}；{fix}")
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
    return {
        "full_suite_ci_account": ci_account.strip() if ci_account else None,
        "full_suite_ci_check": check.strip(),
        "test": (cfg or {}).get("test", {}),
        "roles": load_roles(cfg),
        "coordinator": coordinator_session(cfg, ws),
        "accounts": resolve_accounts(cfg),
        "separation_violations": [list(v) for v in check_separation(cfg)],
        "chain": load_chain(cfg, ws),
        "chain_vendor_violations": [list(v) for v in check_chain_vendor(cfg, ws)],
        "same_vendor_override": same_vendor_override(cfg, ws),
        "vendor_warnings": vendor_warnings(cfg, ws),
        "start_args": {k: start_args(k, "{name}") for k in AGENTS},
        "agent_settings": settings_for(cfg),
        "language": effective_language(cfg, ((cfg or {}).get("forge") or {}).get("repo")),
    }


def main(argv=None):
    import json
    import sys
    import tomllib
    argv = sys.argv[1:] if argv is None else argv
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
