#!/usr/bin/env python3
"""Claude Code PreToolUse 的 Git 與 GitHub 保護範本。"""
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))
from policy import _canon_tokens, _split


def decide(command):
    """回傳 (allow 或 deny, 不含指令內容的理由)。"""
    for segment in _split(command):
        words = _canon_tokens(segment)
        if not words:
            continue
        if words[0] == "gh" and words[1:3] == ["pr", "merge"]:
            if any(word.partition("=")[0] == "--admin" for word in words[3:]):
                return "deny", "禁止使用 --admin 合併 PR"
    return "allow", ""


def main():
    if os.environ.get("HERDR_TRACKS_AGENT") != "1":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    tool_input = data.get("tool_input")
    command = tool_input.get("command") if isinstance(tool_input, dict) else None
    if not isinstance(command, str):
        return 0
    verdict, reason = decide(command)
    if verdict == "deny":
        print("已擋下：" + reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
