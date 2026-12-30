import subprocess
import sys
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"


class WorktreePolicyTest(unittest.TestCase):
    def test_direct_cleanup_denied(self):
        roles = ("builder", "lead", "coordinator", "supervisor", "admin",
                 "tester", "test_writer", "reviewer", "researcher")
        commands = (
            "git worktree remove --force ../x",
            "git worktree remove ../x",
            "git -C . worktree remove -f ../x",
            "git worktree prune",
            "LANG=C git worktree prune",
            "git status && git worktree remove -f ../x",
            "git branch -d topic",
            "git branch -D topic",
            "git -C . branch --delete --force topic",
        )
        ws = Path.cwd()
        wt = ws / "worktree/1045/guard"
        for command in commands:
            for role in roles:
                with self.subTest(command=command, role=role):
                    result = subprocess.run(
                        [sys.executable, "-I", POLICY, "check-command", command,
                         "--role", role, "--cwd", wt, "--ws", ws, "--worktree", wt],
                        capture_output=True, text=True,
                    )
                    self.assertEqual(result.stdout.strip(), "deny", result.stderr)
                    self.assertEqual(result.returncode, 2)
                    self.assertIn("cleanup.py", result.stderr)
