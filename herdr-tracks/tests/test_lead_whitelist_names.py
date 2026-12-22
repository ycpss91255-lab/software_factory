import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, TEST_CALC, ReplayRepo, red_message


class WhitelistNames(unittest.TestCase):
    def test_whitelist_matches_unittest_and_bats_failure_names(self):
        bats = "test/bats/unit/add_spec.bats"
        for command, summary in (
            (DISCOVER, "FAIL: test_add (test_calc.CalcTest.test_add)"),
            (f"just test bats-path {bats}", "not ok 1 test_add in 52ms"),
        ):
            with self.subTest(command=command):
                repo = ReplayRepo(self)
                path = "tests/test_calc.py"
                source = TEST_CALC.format(a=1, b=2, want=3)
                mock = "        from unittest.mock import Mock\n        value = Mock(return_value=3)()\n"
                assertion = "        self.assertEqual(value, 3)\n"
                repo.write(path, source + mock + assertion, repo.wt)
                env = os.environ.copy()
                if command.startswith("just "):
                    repo.write(bats, '@test "test_add" { true; }\n', repo.wt)
                    repo.write("just", (
                        "#!/bin/sh\n"
                        f'[ "$*" = "test bats-path {bats}" ] || exit 2\n'
                        "if grep -q 'return 0' calc.py; then echo 'not ok 1 test_add in 7ms'; exit 1; fi\n"
                        "echo 'ok 1 test_add'\n"
                    ), repo.root)
                    Path(repo.root, "just").chmod(0o755)
                    env["PATH"] = repo.root + os.pathsep + env["PATH"]
                red = repo.commit(red_message(command, summary), repo.wt)
                prior = repo.green(red)
                repo.git("update-ref", "refs/remotes/origin/topic", prior)
                repo.write(path, source + "        value = calc.add(2, 1)\n" + assertion, repo.wt)
                repo.commit("test(calc): premise — 驗證實際加法（#1）\n\n原因：移除 mock。", repo.wt)
                result = subprocess.run(
                    [sys.executable, "-I", str(Path(_paths._ROOT) / "use" / "lead_decision.py"),
                     "--category", "strengthen_tests", "--worktree", repo.wt,
                     "--branch", "topic", "--base", "base", "--box", repo.box],
                    capture_output=True, text=True, env=env)
                self.assertEqual(result.returncode, 0, result.stderr or result.stdout)
                report = json.loads(result.stdout)
                self.assertIs(report["checks"]["red_names"]["passed"], True)
                self.assertIs(report["checks"]["replay"]["passed"], True)
                self.assertIs(report["allowed"], True)
