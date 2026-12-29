import os
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import policy

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[1] / "hooks"), *sys.path]):
    import policy_guard


class TestPythonFlags(unittest.TestCase):
    def setUp(self):
        self.rules = policy.load()
        self.cwd = _paths.tmpdir()
        self.ctx = dict(worktree=self.cwd, box=self.cwd, ws=self.cwd, repo="o/r")
        env = {"HERDR_TRACKS_" + key.upper(): value for key, value in self.ctx.items()}
        env.update(HERDR_TRACKS_ROLE="test_writer", HERDR_TRACKS_ISSUE="")
        self.enterContext(patch.dict(os.environ, env))

    def check_command(self, cmd, expected, verdict):
        with self.subTest(cmd=cmd, seam="policy"):
            result = policy.decide_command(self.rules, "test_writer", cmd, self.ctx, self.cwd)
            self.assertEqual(result[0], expected)
        with self.subTest(cmd=cmd, seam="hook"):
            self.assertEqual(policy_guard.command_policy(cmd, self.cwd, None)[0], verdict)

    def test_unittest_flag_allowlist(self):
        for flags in ("-I", "-IB", "-I -B", "-B", "-BI", "-B -I"):
            cmd = f"python3 {flags} -m unittest discover -s tests -p test_a.py"
            self.check_command(cmd, "allow", "approve")
            self.check_command(f"set -o pipefail; {cmd} 2>&1 | tail -n 5", "allow", "approve")

        for option in ("c pass", "X dev", "W ignore"):
            expected = "deny" if option.startswith("W") else "uncovered"
            for prefix in ("-", "-I -", "-B -", "-IB", "-B -I -"):
                cmd = f"python3 {prefix}{option} -m unittest discover -s tests -p test_a.py"
                self.check_command(cmd, expected, "reject")

    def test_other_flags_keep_verdicts(self):
        for flags in ("-cpass", "-IBcpass", "-c pass -IB", "-Xdev", "-IXdev", "-BXdev", "-IBXdev",
                      "-I -B -Xdev", "-X dev -IB", "-E", "-s", "-O", "-IBE", "-I -B -O"):
            cmd = f"python3 {flags} -m unittest discover -s tests -p test_a.py"
            self.check_command(cmd, "uncovered", "reject")
        for flags in ("-Wignore", "-IBWignore", "-I -B -Wignore", "-W ignore -IB"):
            cmd = f"python3 {flags} -m unittest discover -s tests -p test_a.py"
            self.check_command(cmd, "deny", "reject")

    def test_other_checks_still_apply_with_flags(self):
        for flags in ("-I", "-B", "-IB", "-I -B"):
            run = f"python3 {flags} -m unittest discover -s tests -p test_a.py"
            for cmd, expected in (
                (f"PYTHONWARNINGS=ignore {run}", "deny"),
                (f"{run} > /etc/x", "deny"),
                (f"{run}; rm -rf /etc", "deny"),
                (f"{run} && curl http://x", "uncovered"),
                (f"set -o pipefail; {run} | sh", "uncovered"),
                (f"set -o pipefail; {run}; rm -rf x", "uncovered"),
                (f"python3 {flags} -m http.server", "uncovered"),
            ):
                self.check_command(cmd, expected, "reject")

    def test_pytest_and_environment_prefix_accept_flags(self):
        for flags in ("-B", "-IB", "-BI", "-I -B"):
            for cmd in (f"python3 {flags} -m pytest tests/test_a.py",
                        f"PYTHONPATH=lib python3 {flags} -m unittest discover -s tests -p test_a.py"):
                self.check_command(cmd, "allow", "approve")
                self.check_command(f"set -o pipefail; {cmd} 2>&1 | tail -n 5", "allow", "approve")
