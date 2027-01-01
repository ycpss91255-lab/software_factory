#!/usr/bin/env python3
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from policy_guard import policy, pr_denial, space_denial
import rm_guard

SUBS = ("api|pr|issue|repo|release|run|workflow|label|gist|project|ruleset|search|secret|variable|cache|"
        "codespace|org|status|browse|alias|extension|ssh-key|gpg-key")
CALL = re.compile(rf"(?:^|[\s;&|(`]|\$\()gh\s+(?:{SUBS})\b")
UNSET = re.compile(r"env\s+(?:\S+\s+)*-u\s+GH_TOKEN|unset\s+GH_TOKEN|\bGH_TOKEN=(?=\s|$)")
TOKEN_IN_CMD = re.compile(r"GH_TOKEN=\S")
MESSAGE = ("已擋下：agent pane 內的 gh 指令必須明確帶帳號，不能依賴 gh 的 active 帳號。\n"
           "請改成：GH_TOKEN=$(gh auth token --user <你的角色帳號>) gh ...")


AGY_TOOL = "run_command"
AGY_FAIL = "已擋下：hook 無法判定這個 agy 工具呼叫（{why}；agy 的 guard 為 fail-closed，#629）"


def blocked(cmd):
    if not CALL.search(cmd):
        return False
    if UNSET.search(cmd):
        return True
    return not (TOKEN_IN_CMD.search(cmd) or os.environ.get("GH_TOKEN"))


def agy_command(data):
    if not isinstance(data, dict):
        raise ValueError("輸入不是物件")
    call = data.get("toolCall")
    if not isinstance(call, dict):
        raise ValueError("沒有 toolCall")
    if call.get("name") != AGY_TOOL:
        raise ValueError(f"未知的工具 {call.get('name')!r}")
    args = call.get("args")
    cmd = args.get("CommandLine") if isinstance(args, dict) else None
    if not isinstance(cmd, str):
        raise ValueError("沒有可判定的 CommandLine")
    return cmd


def agy_deny(reason):
    print(json.dumps({"decision": "deny", "reason": reason}, ensure_ascii=False))
    return 0


def denial(cmd, cwd=None):
    reason = space_denial(cmd)
    if reason:
        return "已擋下：" + reason
    if os.environ.get("HERDR_TRACKS_AGENT") == "1" and blocked(cmd):
        return MESSAGE
    return pr_denial(cmd, cwd)


def worker_test_denial(cmd, cwd):
    env = os.environ
    if env.get("HERDR_TRACKS_AGENT") != "1" or not env.get("HERDR_TRACKS_AGENT_NAME"):
        return None
    ctx = {key: env[name] for key, name in (("ws", "HERDR_TRACKS_WS"), ("worktree", "HERDR_TRACKS_WORKTREE"))
           if env.get(name)}
    reason = policy.remote_test_denial(cmd, ctx, cwd or os.getcwd())
    return "已擋下：" + reason if reason else None


def agy_main():
    try:
        data = json.load(sys.stdin)
        cmd = agy_command(data)
        cwd = data.get("cwd")
        reason = denial(cmd, cwd) or worker_test_denial(cmd, cwd) or rm_guard.agy_denial(cmd, cwd)
        return agy_deny(reason) if reason else 0
    except Exception as e:
        if os.environ.get("HERDR_TRACKS_AGENT") != "1":
            return 0
        return agy_deny(AGY_FAIL.format(why=f"{type(e).__name__}: {e}"))


def main():
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return 0
    if not isinstance(data, dict) or data.get("tool_name") != "Bash":
        return 0
    args = data.get("tool_input")
    cmd = args.get("command") if isinstance(args, dict) else None
    reason = denial(cmd, data.get("cwd")) if isinstance(cmd, str) else None
    if not reason and isinstance(cmd, str):
        reason = rm_guard.guard(data, codex=sys.argv[1:] == ["--codex"])
    if not reason:
        return 0
    print(reason, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(agy_main() if sys.argv[1:] == ["--agy"] else main())
