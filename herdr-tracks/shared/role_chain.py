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
