import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import unittest

import _paths
from test_shell_ready import SlowShellHerdr, drive_args, run_ensure

GUARD = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class CodexPolicyWorktreeReadTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir())
        self.worktree = self.ws / "worktree" / "790" / "policy"
        self.worktree.mkdir(parents=True)
        (self.worktree / "file.txt").write_text("content", encoding="utf-8")

    def pane_env(self, name):
        pane = SlowShellHerdr()
        run_ensure(pane, drive_args(kind="codex", name=name, ws=str(self.ws), cwd=str(self.ws),
                                    box=str(self.ws / ".box"), repo="org/project", worktree=str(self.worktree)))
        init = next(cmd for _, cmd in pane.typed if "HERDR_TRACKS_AGENT=" in cmd)
        return dict(token.split("=", 1) for token in shlex.split(init.split("; cd ")[0])
                    if token.startswith("HERDR_TRACKS_") and "=" in token)

    def guard(self, command, env):
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "cwd": str(self.ws), "tool_input": {"command": command}}
        return subprocess.run([sys.executable, "-I", str(GUARD)], env=dict(env, PATH=os.defpath),
                              input=json.dumps(payload), text=True, capture_output=True)

    def test_launched_read_only_roles_can_read_but_not_write_issue_worktree(self):
        for name in ("sf-i790-tester-r2", "sf-i790-review-standards-r2"):
            env = self.pane_env(name)
            for command in (f"cd {self.worktree}", f"sha256sum {self.worktree}/file.txt"):
                with self.subTest(name=name, command=command.split()[0]):
                    result = self.guard(command, env)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")
            with self.subTest(name=name, command="touch"):
                result = self.guard(f"touch {self.worktree}/file.txt", env)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertTrue(result.stderr.strip())
