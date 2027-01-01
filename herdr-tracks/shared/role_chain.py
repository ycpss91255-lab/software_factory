import hashlib
import json
import os

AGENTS = ("claude", "codex", "agy")
ALIASES = {
    "claude-code": "claude", "claude_code": "claude", "anthropic": "claude",
    "codex-cli": "codex", "codex_cli": "codex", "openai": "codex",
    "antigravity": "agy", "google": "agy",
}
CHAIN_KEYS = ("test_writers", "acceptance", "code_review", "final_review")
DEFAULT_CHAIN = {"test_writers": ("codex", "claude"), "code_review": "codex"}
LEGACY_SOURCE = {"acceptance": "review", "final_review": "review"}
LEGACY_REVIEW_DEFAULT = "claude"
SETTING_KEYS = {k: "role_" + k for k in CHAIN_KEYS}


def percent(value):
    return type(value) in (int, float) and 0 <= value <= 100


def switch_policy(raw):
    data = json.loads(raw) if isinstance(raw, str) else raw
    error = "請使用者確認角色優先順序 priority 與每家保留百分比 reserve"
    if not isinstance(data, dict):
        raise ValueError(error)
    if "enabled" in data and type(data["enabled"]) is not bool:
        raise ValueError("enabled 必須是 true 或 false")
    if set(data) == {"enabled"}:
        return data
    if set(data) - {"allow_unknown", "enabled"} != {"priority", "reserve"}:
        raise ValueError(error)
    order, reserve = data["priority"], data["reserve"]
    if not isinstance(order, dict) or not order or not isinstance(reserve, dict):
        raise ValueError(error)
    if any(k not in AGENTS or not percent(v) for k, v in reserve.items()):
        raise ValueError(error)
    allowed = data.get("allow_unknown", [])
    if (not isinstance(allowed, list) or any(a not in AGENTS or a not in reserve for a in allowed)
            or len(set(allowed)) != len(allowed)):
        raise ValueError("allow_unknown 必須列出不重複且已設定保留值的廠牌")
    for key, agents in order.items():
        if key not in (*CHAIN_KEYS, "coding", "research") or not isinstance(agents, list) or not agents:
            raise ValueError(error)
        if any(a not in AGENTS or a not in reserve for a in agents) or len(set(agents)) != len(agents):
            raise ValueError(error)
    return data


def canonical(value):
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    key = ALIASES.get(key, key)
    return key if key in AGENTS else None


VENDOR = {"claude": "anthropic", "codex": "openai", "agy": "google"}
VIOLATION_IDS = ("coding≠review", "final_review≠coding", "test_writers≠coding")
OVERRIDE_KEY = "allow_same_vendor"
OVERRIDE_SETTING = "allow_same_vendor"
MIN_REASON = 4
NOT_A_REASON = ("y", "yes", "n", "no", "ok", "true", "false")


def reason_problem(text):
    if not isinstance(text, str) or not text.strip():
        return "empty"
    t = text.strip()
    if t.lower() in NOT_A_REASON or len(t) < MIN_REASON:
        return "too_short"
    return None


def override_path(ws):
    return os.path.join(ws, ".herdr-tracks", "settings", OVERRIDE_SETTING + ".json")


def roles_fingerprint(table):
    text = json.dumps(table or {}, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_record(text):
    try:
        d = json.loads(text) if isinstance(text, str) else None
    except ValueError:
        return None
    if not isinstance(d, dict) or set(d) != {"reason", "waive", "roles"}:
        return None
    if reason_problem(d["reason"]) or not isinstance(d["roles"], str) or not d["roles"].startswith("sha256:"):
        return None
    waive = d["waive"]
    if not isinstance(waive, list) or not waive or not all(isinstance(w, str) and w in VIOLATION_IDS for w in waive):
        return None
    return {"reason": d["reason"].strip(), "waive": sorted(set(waive)), "roles": d["roles"]}


def format_record(reason, waive, fingerprint):
    return json.dumps({"reason": reason.strip(), "waive": sorted(set(waive)), "roles": fingerprint},
                      sort_keys=True, ensure_ascii=False)


def read_override(ws):
    path = override_path(ws)
    if not os.path.exists(path):
        return "absent", path
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "bad", path
    rec = parse_record(d.get("value")) if isinstance(d, dict) and d.get("key") == OVERRIDE_SETTING else None
    return ("ok", rec) if rec else ("bad", path)


def parse_writers(text):
    if not isinstance(text, str) or not text.strip():
        return None, "empty"
    out = []
    for part in text.split(","):
        c = canonical(part)
        if c is None:
            return None, "unknown"
        if c in out:
            return None, "duplicate"
        out.append(c)
    return out, None


def parse_one(text):
    c = canonical(text)
    return (c, None) if c else (None, "unknown")


def parse(key, text):
    return parse_writers(text) if key == "test_writers" else parse_one(text)


def config_value(key, table):
    if key not in table:
        return None
    v = table[key]
    if key == "test_writers":
        if not isinstance(v, list) or not v:
            return None
        out = [canonical(x) for x in v]
        return None if None in out or len(set(out)) != len(out) else out
    return canonical(v)


def config_defaults(table):
    out = {}
    for key in CHAIN_KEYS:
        if key in table:
            v = config_value(key, table)
        elif key in LEGACY_SOURCE:
            src = table.get(LEGACY_SOURCE[key], LEGACY_REVIEW_DEFAULT)
            v = canonical(src)
        else:
            v = DEFAULT_CHAIN[key]
        if v is None:
            out[key] = None
        else:
            out[key] = ",".join(v) if key == "test_writers" else v
    return out


def setting_path(ws, setting):
    return os.path.join(ws, ".herdr-tracks", "settings", setting + ".json")


def read_chain_record(ws, key):
    path = setting_path(ws, SETTING_KEYS[key])
    if not os.path.exists(path):
        return "absent", None, path
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "bad", None, path
    if not isinstance(d, dict) or d.get("key") != SETTING_KEYS[key]:
        return "bad", None, path
    value, problem = parse(key, d.get("value"))
    return ("bad", None, path) if problem else ("ok", value, path)


def record_conflicts(ws, table):
    out = []
    for key in CHAIN_KEYS:
        state, value, _ = read_chain_record(ws, key)
        cfg = config_value(key, table)
        if state == "ok" and cfg is not None and cfg != value:
            out.append(key)
    return out


def effective_chain(table, ws):
    out = {}
    for key in CHAIN_KEYS:
        state, value, _ = read_chain_record(ws, key) if ws else ("absent", None, None)
        if state == "bad":
            return None
        if state == "ok":
            out[key] = value
            continue
        if key in table:
            out[key] = config_value(key, table)
        elif key in LEGACY_SOURCE:
            out[key] = canonical(table.get(LEGACY_SOURCE[key], LEGACY_REVIEW_DEFAULT))
        else:
            d = DEFAULT_CHAIN[key]
            out[key] = list(d) if key == "test_writers" else d
        if out[key] is None:
            return None
    return out


def chain_answered(ws):
    return all(read_chain_record(ws, key)[0] != "absent" for key in CHAIN_KEYS)


def violation_ids(table, ws):
    coding = canonical(table.get("coding", "codex"))
    chain = effective_chain(table, ws)
    if coding is None or chain is None:
        return None
    builder = VENDOR[coding]
    out = []
    if VENDOR[chain["final_review"]] == builder:
        out.append("final_review≠coding")
    if all(VENDOR[w] == builder for w in chain["test_writers"]):
        out.append("test_writers≠coding")
    return out
