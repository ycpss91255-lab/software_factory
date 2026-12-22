import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CodexPolicyAutoTest(unittest.TestCase):
    def guard(self, command, role):
        root = Path(__file__).resolve().parents[1]
        env = {"HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_WORKTREE": str(root.parent),
               "HERDR_TRACKS_ISSUE": "790", "HERDR_TRACKS_ROLE": role,
               "HERDR_TRACKS_REPO": "org/project", "PATH": os.defpath}
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                   "cwd": str(root.parent), "tool_input": {"command": command}}
        return subprocess.run([sys.executable, "-I", str(root / "hooks" / "policy_guard.py")],
                              input=json.dumps(payload), env=env, text=True, capture_output=True)

    def test_uncovered_local_read_is_allowed_only_inside_worktree(self):
        for role in ("builder", "tester", "reviewer", "test_writer"):
            with self.subTest(role=role, target="inside"):
                result = self.guard("sha256sum herdr-tracks/VERSION", role)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")
            with self.subTest(role=role, target="outside"):
                result = self.guard("sha256sum /etc/hostname", role)
                self.assertEqual(result.returncode, 2, result.stdout)
                self.assertTrue(result.stderr.strip())
