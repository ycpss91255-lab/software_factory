import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

HOOK = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class BodyTest(unittest.TestCase):
    def test_body_required(self):
        with tempfile.TemporaryDirectory() as cwd:
            env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="7")
            for body in ("Closes #7\nFixes #8", "無", None, b"\xff",
                         "Single-issue-exempt: batch\nCloses #7\nCloses #8",
                         "Single-issue-exempt: batch\nCloses #7", "Closes #7"):
                path = Path(cwd, "body.md")
                if body is None:
                    path.unlink()
                else:
                    path.write_bytes(body.encode() if isinstance(body, str) else body)
                allowed = body == "Closes #7"
                for agent in ("claude", "codex", "agy"):
                    commands = ["pr create --title demo --body-file body.md"]
                    if not allowed:
                        commands.append("pr edit 12 --body-file body.md")
                    if body == "Closes #7\nFixes #8":
                        commands.extend(["api -X POST repos/o/r/pulls -f 'body=Closes #7 Fixes #8'",
                                         "api -X PATCH repos/o/r/pulls/12 -f 'body=Closes #7 Fixes #8'"])
                    for args in commands:
                        with self.subTest(agent=agent, body=body, args=args):
                            cmd = "GH_TOKEN=$(gh auth token --user demo) gh " + args
                            event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                     "tool_input": {"command": cmd}, "cwd": cwd}
                            argv = [sys.executable, "-I", str(HOOK)]
                            if agent == "agy":
                                argv.append("--agy")
                                event = {"toolCall": {"name": "run_command", "args": {"CommandLine": cmd}}}
                            else:
                                event["session_id"] = agent
                            result = subprocess.run(argv, env=env, cwd=cwd, input=json.dumps(event),
                                                    text=True, capture_output=True)
                            if agent == "agy":
                                self.assertEqual(result.returncode, 0, result.stderr)
                                reply = json.loads(result.stdout or "{}")
                                self.assertEqual(reply.get("decision") == "deny", not allowed)
                                reason = reply.get("reason", "")
                            else:
                                self.assertEqual(result.returncode, 0 if allowed else 2, result.stderr)
                                reason = result.stderr
                            if not allowed and args.startswith("pr create"):
                                self.assertRegex(reason, r"(?i)issue.*PR|PR.*issue")
