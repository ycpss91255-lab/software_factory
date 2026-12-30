import subprocess
import sys
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"
WT = "/w/ws/worktree/1/demo"


class GitChangesTest(unittest.TestCase):
    def check_commands(self, commands, expected):
        for role in ("builder", "test_writer"):
            for command in commands:
                with self.subTest(role=role, command=command):
                    result = subprocess.run(
                        [sys.executable, "-I", str(POLICY), "check-command",
                         "--role", role, "--cwd", WT, "--worktree", WT,
                         "--ws", "/w/ws", "--box", "/w/ws/.box", command],
                        capture_output=True, text=True,
                    )
                    self.assertIn((result.stdout.strip(), result.returncode), expected, result.stderr)

    def test_config_writes_denied(self):
        self.check_commands((
            "git config core.editor true",
            "git -C . config --local --unset core.editor",
            "git config --global --add alias.demo status",
            "git config --remove-section alias",
        ), {("deny", 2)})
        self.check_commands(("git config --get core.editor",), {("allow", 0), ("uncovered", 3)})
