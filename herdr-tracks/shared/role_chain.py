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


def canonical(value):
    if not isinstance(value, str):
        return None
    key = value.strip().lower()
    key = ALIASES.get(key, key)
    return key if key in AGENTS else None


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


def read_override(ws):
    path = override_path(ws)
    if not os.path.exists(path):
        return "absent", path
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError):
        return "bad", path
    if not isinstance(d, dict) or d.get("key") != OVERRIDE_SETTING or reason_problem(d.get("value")):
        return "bad", path
    return "ok", d["value"].strip()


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
