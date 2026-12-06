"""角色分配：設定檔 [roles] → 各角色由哪個 agent 負責。

支援的 agent：claude、codex、agy。預設值與現行流程一致：
codex 實作、claude 監督與 review／issue 審核、agy 研究。
"""
import os
import re
import sys

_SHARED = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "shared")
if _SHARED not in sys.path:
    sys.path.insert(0, _SHARED)
import role_chain  # noqa: E402

AGENTS = role_chain.AGENTS

DEFAULT_ROLES = {
    "coding": "codex",      # 實作
    "supervise": "claude",  # 監督實作中的 agent
    "review": "claude",     # PR review
    "triage": "claude",     # issue／PR 審核
    "research": "agy",      # 研究查詢
}


# 廠牌（#308）：reviewer 與 builder 不得同廠牌，讓盲點不重疊
VENDOR = role_chain.VENDOR
# 別名（比對前一律去頭尾空白、轉小寫）：廠牌名與 CLI 常見全名都視為同一個 agent
ALIASES = role_chain.ALIASES
# 須不同廠牌的角色組：兩位 reviewer（spec、standards）與 tester 都沿用 review 的 agent，
# 所以「至少一位不同」與「兩位都不同」目前是同一個判斷
VENDOR_SEPARATION = (("coding", "review"),)


def canonical_agent(role, agent):
    """設定值 → 正式 agent 名稱（去空白、轉小寫、解析別名）；空值、非字串或不支援丟 ValueError。"""
    if not isinstance(agent, str):
        raise ValueError(f"角色 {role} 的 agent 必須是字串，目前是 {type(agent).__name__}；可用：{', '.join(AGENTS)}")
    key = agent.strip().lower()
    key = ALIASES.get(key, key)
    if key not in AGENTS:
        raise ValueError(f"角色 {role} 的 agent {agent!r} 不支援；可用：{', '.join(AGENTS)}")
    return key


def load_roles(cfg):
    """合併設定檔的 [roles] 與預設值（agent 名稱正規化）；不支援的角色或 agent 丟 ValueError。
    lead（[roles] supervise）與 coordinator（[coordinator] cli）限 claude（#380），不符也丟 ValueError。"""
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


# ---- lead 與 coordinator 限 claude（#380，暫定）：兩者以 Claude Code 的 session message 溝通（-n 命名、SendMessage 傳送），
# 接收端會標示為 agent 訊息、與使用者輸入分得開；其他 CLI 沒有這個機制。日後支援其他 CLI 再放寬 ----
SESSION_CLI = "claude"
COORDINATOR_KEYS = ("name", "cli")
_SESSION_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_ISSUE_AGENT = re.compile(r"^i\d+(?:$|[^A-Za-z])")   # i<n>、i<n>-… 是 issue team 的名稱（政策視為該 issue 自己的 agent）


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
    """lead（[roles] supervise）與 coordinator（[coordinator] cli，沒寫視為 claude）不是 claude 就丟 ValueError 並說明原因。"""
    lead_cli = (roles or {}).get("supervise", DEFAULT_ROLES["supervise"])
    why = ("lead 與 coordinator 以 Claude Code 的 session message 溝通（接收端標示為 agent 訊息，與使用者輸入分得開），"
           "目前只有 claude 支援（#380，暫定；日後支援其他 CLI 再放寬）")
    if lead_cli != SESSION_CLI:
        raise ValueError(f"lead 的 CLI（[roles] supervise）必須是 {SESSION_CLI}，目前是 {lead_cli!r}：{why}")
    cli = _coordinator_table(cfg).get("cli", SESSION_CLI)
    if canonical_agent("coordinator", cli) != SESSION_CLI:
        raise ValueError(f"coordinator 的 CLI（[coordinator] cli）必須是 {SESSION_CLI}，目前是 {cli!r}：{why}")


def validate_session_name(name):
    """session 名稱（claude -n）：英數開頭的英數與 . _ -，最多 64 字；不得是 i<n> 開頭（那是 issue team 的名稱）。不合法丟 ValueError。"""
    if not isinstance(name, str) or not _SESSION_NAME.match(name):
        raise ValueError(f"[coordinator] name 不合法：{name!r}（英數開頭，只能有英數與 . _ -，最多 64 字）")
    if _ISSUE_AGENT.match(name):
        raise ValueError(f"[coordinator] name 不得以 i<編號> 開頭：{name!r} 會被視為 issue team 的 agent")
    return name


COORDINATOR_REQUIRED = ("設定缺少 [coordinator] name：coordinator 以 claude -n <name> 啟動，lead 的 session message 送到這個名稱；"
                        "不猜預設名稱（猜錯會送到不存在的 session，#380）")


def coordinator_session(cfg):
    """[coordinator] name（coordinator 以 claude -n <name> 啟動的 session 名稱，#380）；沒寫回 None（派工與啟動 lead 時必填），
    不合法丟 ValueError。"""
    name = _coordinator_table(cfg).get("name")
    return None if name is None else validate_session_name(name)


def require_coordinator(name):
    """派工或啟動 lead 時必須有 coordinator 的 session 名稱；沒有就丟 ValueError（訊息指名 [coordinator] name）。"""
    if not name:
        raise ValueError(COORDINATOR_REQUIRED)
    return validate_session_name(name)


def check_vendor(cfg):
    """回傳同廠牌違規清單 [(角色A, 角色B, 廠牌)]（含預設值造成的相同）；設定有誤丟 ValueError。"""
    roles = load_roles(cfg)
    return [(a, b, VENDOR[roles[a]]) for a, b in VENDOR_SEPARATION if VENDOR[roles[a]] == VENDOR[roles[b]]]


def check_chain_vendor(cfg, ws=None):
    builder = VENDOR[load_roles(cfg)["coding"]]
    chain = load_chain(cfg, ws)
    out = []
    if VENDOR[chain["final_review"]] == builder:
        out.append(("final_review", "coding", builder))
    if all(VENDOR[w] == builder for w in chain["test_writers"]):
        out.append(("test_writers", "coding", builder))
    return out


INIT_COMMAND = "python3 -I herdr-tracks/init/init.py --ws <ws> --config <設定檔>"


FLAG_REFUSED = ("設定檔不得寫 [roles] allow_same_vendor：同廠牌例外只由使用者經 init 在終端機確認的記錄"
                "（<ws>/.herdr-tracks/settings/allow_same_vendor.json）表達，設定檔旗標永遠不能開啟它，agent 不得自行設定；"
                f"請移除該鍵，需要例外時請使用者在終端機執行 {INIT_COMMAND}")


def violation_ids(cfg, ws=None):
    return sorted(f"{a}≠{b}" for a, b, _ in check_vendor(cfg) + check_chain_vendor(cfg, ws))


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
    hits = check_vendor(cfg) + check_chain_vendor(cfg, ws)
    return [f"{a}≠{b} 未分離（都是 {v}）：使用者經 init 明確允許同廠牌，原因：{reason}" for a, b, v in hits]


def kind_for(role, roles):
    """角色 → herdr agent kind。"""
    if role not in roles:
        raise ValueError(f"未知的角色 {role!r}；可用角色：{', '.join(roles)}")
    return roles[role]


# ---- model／effort：角色 → 設定（未指定 = 該 agent 的預設值，不傳參數）----
# 可指定設定的角色：[roles] 的角色，加上 tester（沿用 review 的 agent）。
# driver（原 JS 流程腳本的薄驅動）已移除（#316）：舊設定檔寫了也只警告，不是錯誤
AGENT_SETTING_ROLES = tuple(DEFAULT_ROLES) + ("tester",)
_KIND_ROLE_FALLBACK = {"tester": "review"}   # tester 的 agent 沿用 review 角色


def load_agent_settings(cfg):
    """設定檔 [agents.<角色>] 的 model／effort → {角色: {"model": str|None, "effort": str|None}}。
    空字串視為未指定；非字串丟 ValueError。沒有程式使用的角色鍵（例如已移除的 driver）忽略，
    並在標準錯誤警告一行（#316）。"""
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
    """每個角色的 agent 種類與啟動參數：{角色: {"kind", "model", "effort", "args"}}。
    設定不被該 agent 支援時丟 ValueError（訊息含角色）。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:   # python -I 不會自動加入腳本目錄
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


# ---- 語言：由使用者在設定檔 [language] 指定（#127）----
DEFAULT_LANGUAGE = "zh-TW"


def _valid_tag(tag):
    import re
    return isinstance(tag, str) and re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]+)*", tag) is not None


def load_language(cfg):
    """設定檔 [language] → {"default", "external", "internal_owners"}。
    external 空字串或沒寫 = 同 default；internal_owners 是「屬於自己組織」的 repo owner 清單；不合法的值丟 ValueError。"""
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
    """這次執行實際使用的語言：repo 的 owner 不在 internal_owners（且清單非空）才用 external，否則用 default。"""
    lang = load_language(cfg)
    owner = (repo or "").split("/")[0]
    if lang["internal_owners"] and owner and owner not in lang["internal_owners"]:
        return lang["external"]
    return lang["default"]


# ---- GitHub 帳號：角色 → 帳號 ----
ACCOUNT_ROLES = ("admin", "lead", "supervisor", "builder", "tester", "reviewer", "researcher",
                 "test_writer", "acceptance", "final_reviewer")
# lead 為 issue lead 專用帳號，不回退到其他角色；supervisor 為 lead 的舊別名（未設 lead 時沿用）
# 未指定時回退到 supervisor 的帳號（admin、lead、builder、tester 不回退）
FALLBACK_TO_SUPERVISOR = ("reviewer", "researcher")
# 立場相對的角色組：兩邊必須是不同帳號。builder 對檢查它的 tester／reviewer、批准者（lead，舊別名 supervisor）
# 對被批准者（builder、reviewer）；tester 與 reviewer 都檢查 builder、彼此不批准，不是相對角色（#314）。
# [forge.separation] 只能加嚴：自訂配對與預設合併，不能移除預設配對
DEFAULT_SEPARATION = (("builder", "tester"), ("builder", "reviewer"), ("builder", "supervisor"),
                      ("builder", "lead"), ("lead", "reviewer"),
                      ("builder", "test_writer"), ("builder", "acceptance"), ("builder", "final_reviewer"),
                      ("lead", "final_reviewer"))


def resolve_accounts(cfg):
    """設定檔 [forge.accounts] → {角色: 帳號}，含回退；未知角色丟 ValueError。"""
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
    """實際要比對的相對角色組：預設配對加上 [forge] separation 的自訂配對（只能加嚴，不能移除預設）。
    角色名稱去空白、轉小寫；未知角色、自我配對、不是兩個角色名稱的項目丟 ValueError。順序固定、無重複（不分前後）。"""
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
    """回傳違規清單 [(角色A, 角色B, 共用帳號)]；帳號比對不分大小寫（GitHub 帳號不分大小寫）。
    沒解析到帳號的角色（如未設定的 tester）不比對；回退與舊別名造成的相同照樣算違規。"""
    pairs = separation_pairs(cfg)
    accts = resolve_accounts(cfg)
    out = []
    for a, b in pairs:
        if a in accts and b in accts and str(accts[a]).casefold() == str(accts[b]).casefold():
            out.append((a, b, accts[a]))
    return out


def resolve_all(cfg, ws=None):
    """workflow 用的一次解析：角色→agent、角色→帳號（含回退）、相對角色違規、各 agent 的啟動參數。
    {name} 為 agent 名稱的佔位，由呼叫端代入。設定有誤時丟 ValueError。"""
    import os
    import sys
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:   # python -I 不會自動加入腳本目錄
        sys.path.insert(0, here)
    from herdr_drive import start_args
    return {
        "roles": load_roles(cfg),
        "coordinator": coordinator_session(cfg),
        "accounts": resolve_accounts(cfg),
        "separation_violations": [list(v) for v in check_separation(cfg)],
        "vendor_violations": [list(v) for v in check_vendor(cfg)],
        "chain": load_chain(cfg, ws),
        "chain_vendor_violations": [list(v) for v in check_chain_vendor(cfg, ws)],
        "same_vendor_override": same_vendor_override(cfg, ws),
        "vendor_warnings": vendor_warnings(cfg, ws),
        "start_args": {k: start_args(k, "{name}") for k in AGENTS},
        "agent_settings": settings_for(cfg),
        "language": effective_language(cfg, ((cfg or {}).get("forge") or {}).get("repo")),
    }


def main(argv=None):
    """python3 use/roles.py <config.toml> → 印出 resolve_all 的 JSON。
    結束碼：0 正常、1 有相對角色共用帳號或 review 與 coding 同廠牌、2 設定有誤。"""
    import json
    import sys
    import tomllib
    argv = sys.argv[1:] if argv is None else argv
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
    vendor = (out["vendor_violations"] or out["chain_vendor_violations"]) and out["same_vendor_override"] is None
    return 1 if out["separation_violations"] or vendor else 0


if __name__ == "__main__":
    raise SystemExit(main())
