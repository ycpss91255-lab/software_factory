import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class MergeTest(unittest.TestCase):
    def test_verified_merge(self):
        with tempfile.TemporaryDirectory() as cwd:
            gh = Path(cwd, "gh")
            gh.write_text('#!/bin/sh\n[ -n "$REPLY" ] || exit 1\nprintf "%s\\n" "$REPLY"\n')
            gh.chmod(0o755)
            for role, ids, message, allowed in (
                ("admin", [7], "Fixes #7", True),
                ("admin", [7, 8], "", False),
                ("admin", [], "", False),
                ("admin", [7], "Resolves #8", False),
                ("admin", None, "", False),
            ):
                pr = {"body": "Closes #7", "headRefName": "fix/7-demo", "baseRefName": "agent",
                      "closingIssuesReferences": [{"number": i} for i in ids or []],
                      "commits": [{"messageHeadline": "demo", "messageBody": message}]}
                env = dict(PATH=cwd + os.pathsep + os.defpath, HERDR_TRACKS_AGENT="1",
                           HERDR_TRACKS_ROLE=role, HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_REPO="o/r",
                           REPLY=json.dumps(pr) if ids is not None else "")
                commands = ["gh pr merge 12 --merge"]
                if not allowed:
                    commands.append("gh api -X PUT repos/o/r/pulls/12/merge")
                for command in commands:
                    with self.subTest(role=role, ids=ids, message=message, command=command):
                        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": cwd,
                                 "tool_input": {"command": "GH_TOKEN=$(gh auth token --user demo) " + command}}
                        result = subprocess.run([sys.executable, "-I", str(HOOK)], env=env, cwd=cwd,
                                                input=json.dumps(event), text=True, capture_output=True)
                        self.assertEqual(result.returncode, 0 if allowed else 2, result.stderr)
