import json
import os
from pathlib import Path
import subprocess
import sys

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
TOKEN = "GH_TOKEN=$(gh auth token --user demo) "


def fake_gh(cwd):
    gh = Path(cwd, "gh")
    gh.write_text('#!/bin/sh\n[ -n "$REPLY" ] || exit 1\nprintf "%s\\n" "$REPLY"\n')
    gh.chmod(0o755)


def pull(refs, *commits):
    return {"body": "Closes #7", "headRefName": "fix/7-demo", "baseRefName": "agent",
            "closingIssuesReferences": [{"number": n} for n in refs],
            "commits": [{"messageHeadline": head, "messageBody": body} for head, body in commits]}


def verdict(command, cwd, agy=False, reply=None, **marks):
    env = dict(PATH=str(cwd) + os.pathsep + os.defpath, REPLY=json.dumps(reply) if reply else "", **marks)
    argv = [sys.executable, "-I", str(HOOK)]
    if agy:
        argv.append("--agy")
        event = {"hookEventName": "PreToolUse", "cwd": str(cwd),
                 "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
    else:
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(cwd),
                 "tool_input": {"command": command}}
    result = subprocess.run(argv, env=env, cwd=cwd, input=json.dumps(event), text=True, capture_output=True)
    if agy:
        if result.returncode:
            raise AssertionError(result.stderr)
        answer = json.loads(result.stdout or "{}")
        return answer.get("decision") == "deny", answer.get("reason", "")
    if result.returncode not in (0, 2):
        raise AssertionError(result.stderr)
    return result.returncode == 2, result.stderr
