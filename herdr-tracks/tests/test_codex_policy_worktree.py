import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

import _paths
from test_shell_ready import SlowShellHerdr, drive_args, run_ensure


class CodexPolicyWorktreeTest(unittest.TestCase):
    def test_read_only_roles_receive_issue_worktree_without_write_access(self):
        ws = Path(_paths.tmpdir())
        worktree = ws / "worktree" / "790" / "policy"
        worktree.mkdir(parents=True)
        for role, suffix in (("tester", "tester"), ("reviewer", "review-spec")):
            with self.subTest(role=role):
                pane = SlowShellHerdr()
                run_ensure(pane, drive_args(kind="codex", name=f"sf-i790-{suffix}",
                                            ws=str(ws), cwd=str(ws), box=str(ws / ".box"),
                                            worktree=str(worktree)))
                init = next(cmd for _, cmd in pane.typed if "HERDR_TRACKS_AGENT=" in cmd)
                env = dict(token.split("=", 1) for token in shlex.split(init.split("; cd ")[0])
                           if token.startswith("HERDR_TRACKS_") and "=" in token)
                self.assertEqual(env.get("HERDR_TRACKS_ROLE"), role)
                self.assertEqual(env.get("HERDR_TRACKS_WORKTREE"), str(worktree))
                if role == "reviewer":
                    guard = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
                    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                               "cwd": str(ws), "tool_input": {"command": f"touch {worktree}/file"}}
                    result = subprocess.run([sys.executable, "-I", str(guard)], env=dict(env, PATH=os.defpath),
                                            input=json.dumps(payload), text=True, capture_output=True)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertTrue(result.stderr.strip())
