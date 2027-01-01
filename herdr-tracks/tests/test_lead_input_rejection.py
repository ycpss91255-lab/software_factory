import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message
from test_lead_local_premise import PREMISE


class InputRejection(unittest.TestCase):
    def test_rejection_identifies_commit_file_case_and_violation(self):
        path = "tests/test_calc.py"
        source = TEST_CALC.format(a=1, b=2, want=3)
        assertion = "        self.assertTrue(calc.add(1, 2))\n"
        case = "\n    def test_zero(self):\n        self.assertEqual(calc.add(0, 0), 0)\n"
        before = source + assertion + case
        for name, after, item in (
            ("test_add", before.replace(", 3)", ", 4)"), "預期|期望|expected"),
            ("test_add", before.replace(assertion, ""), "斷言|assert"),
            ("test_zero", before.replace(case, ""), "案例|方法|test_count|刪除|移除"),
            ("test_zero", before.replace("    def test_zero", "    @unittest.skip('x')\n    def test_zero"),
             "略過|跳過|skip"),
        ):
            with self.subTest(item=item):
                repo = ReplayRepo(self)
                repo.write(path, before, repo.wt)
                prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
                repo.write(path, after, repo.wt)
                head = repo.commit(PREMISE, repo.wt)
                result = subprocess.run(
                    [sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                     "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                     "--base", "base", "--box", repo.box, "--prior", prior],
                    capture_output=True, text=True)
                report = json.loads(result.stdout)
                self.assertIs(report["allowed"], False)
                failed = "\n".join(f"{key} {check['result']}" for key, check in report["checks"].items()
                                   if not check["passed"])
                self.assertIn(head[:7], failed)
                self.assertIn(path, failed)
                self.assertIn(name, failed)
                self.assertRegex(failed.lower(), item)
