import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message


class UnpairedRed(unittest.TestCase):
    def test_failed_check_identifies_unpaired_red_before_head(self):
        repo = ReplayRepo(self)
        path = "tests/test_calc.py"
        source = TEST_CALC.format(a=1, b=2, want=3)
        repo.write(path, source, repo.wt)
        prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
        source += "\n    def test_limit(self):\n        self.assertEqual(calc.add(100, 1), 100)\n"
        repo.write(path, source, repo.wt)
        red = repo.commit(red_message(DISCOVER, "FAIL: test_limit"), repo.wt)
        repo.write(path, source.replace("add(1, 2)", "add(2, 1)"), repo.wt)
        repo.commit("test(calc): premise — 對調輸入（#1）\n\n原因：驗證交換律。", repo.wt)
        result = subprocess.run(
            [sys.executable, "-I", str(Path(_paths._ROOT) / "use" / "lead_decision.py"),
             "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
             "--base", "base", "--box", repo.box, "--prior", prior],
            capture_output=True, text=True)
        report = json.loads(result.stdout)
        self.assertIs(report["allowed"], False)
        failed = [f"{key} {item['result']}" for key, item in report["checks"].items()
                  if item["passed"] is False]
        self.assertTrue(any(red[:7] in line and
                            any(term in line.lower() for term in ("配對", "綠燈", "重播", "pair", "green", "replay"))
                            for line in failed), failed)
