#!/usr/bin/env python3
import json
import os
import re
import sys

SUBS = ("api|pr|issue|repo|release|run|workflow|label|gist|project|ruleset|search|secret|variable|cache|"
        "codespace|org|status|browse|alias|extension|ssh-key|gpg-key")
CALL = re.compile(rf"(?:^|[\s;&|(`]|\$\()gh\s+(?:{SUBS})\b")
UNSET = re.compile(r"env\s+(?:\S+\s+)*-u\s+GH_TOKEN|unset\s+GH_TOKEN|\bGH_TOKEN=(?=\s|$)")
TOKEN_IN_CMD = re.compile(r"GH_TOKEN=\S")
MESSAGE = ("已擋下：agent pane 內的 gh 指令必須明確帶帳號，不能依賴 gh 的 active 帳號。\n"
           "請改成：GH_TOKEN=$(gh auth token --user <你的角色帳號>) gh ...")


def main():
    if os.environ.get("HERDR_TRACKS_AGENT") != "1":
        return 0
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    cmd = (data.get("tool_input") or {}).get("command")
    if not isinstance(cmd, str) or not CALL.search(cmd):
        return 0
    if UNSET.search(cmd):
        print(MESSAGE, file=sys.stderr)
        return 2
    if TOKEN_IN_CMD.search(cmd) or os.environ.get("GH_TOKEN"):
        return 0
    print(MESSAGE, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
