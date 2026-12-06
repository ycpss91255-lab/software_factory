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
