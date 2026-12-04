"""Claude Code agent pane 的 Git 與 GitHub 保護 hook 範本。"""
import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "shared"))

from policy import _canon_tokens, _split


def decide(command):
    """回傳判定與可顯示的理由。"""
    for segment in _split(command):
        words = _canon_tokens(segment)
        if words and words[:3] == ["gh", "pr", "merge"] and "--admin" in words[3:]:
            return "deny", "禁止使用 --admin 合併"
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
    if not isinstance(tool_input, dict) or not isinstance(tool_input.get("command"), str):
        return 0
    verdict, reason = decide(tool_input["command"])
    if verdict == "deny":
        print(reason, file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
