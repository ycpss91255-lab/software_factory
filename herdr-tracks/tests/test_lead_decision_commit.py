import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message

PREMISE = "test(calc): premise — 調整測試（#1）\n\n原因：調整前提。"
PATH = "tests/test_calc.py"
CHECK = "self.assertEqual(calc.add(1, 2), 3)"


class FailedCommit(unittest.TestCase):
    def test_failed_check_names_item_and_offending_commit_before_head(self):
        source = TEST_CALC.format(a=1, b=2, want=3)
        self.assertIn(CHECK, source)
        weak = source.replace(CHECK, "self.assertTrue(calc.add(1, 2))")
        for case, files, items in (
            ("assertions", {PATH: weak}, ("assertions",)),
            ("scope", {"calc.py": "def add(a, b):\n    return b + a\n"}, ("scope", "tests_only", "範圍", "測試檔")),
        ):
            with self.subTest(case=case):
                repo = ReplayRepo(self)
                repo.write(PATH, source, repo.wt)
                prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
                for name, text in files.items():
                    repo.write(name, text, repo.wt)
                bad = repo.commit(PREMISE, repo.wt)
                extra = "\n    def test_zero(self):\n        self.assertEqual(calc.add(0, 0), 0)\n"
                repo.write(PATH, files.get(PATH, source) + extra, repo.wt)
                repo.commit(PREMISE, repo.wt)
                result = subprocess.run(
                    [sys.executable, "-I", str(Path(_paths._ROOT) / "use" / "lead_decision.py"),
                     "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                     "--base", "base", "--box", repo.box, "--prior", prior],
                    capture_output=True, text=True)
                self.assertEqual(result.returncode, 1, result)
                report = json.loads(result.stdout)
                self.assertIs(report["allowed"], False)
                failed = [f"{key} {item['result']}" for key, item in report["checks"].items()
                          if item["passed"] is False]
                self.assertTrue(any(bad[:7] in line and any(item in line for item in items)
                                    for line in failed), failed)


if __name__ == "__main__":
    unittest.main()
