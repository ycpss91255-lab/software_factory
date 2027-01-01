import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import ASSERTION, FILE, SOURCE
from test_lead_local_premise import PREMISE


class BoundResult(unittest.TestCase):
    def test_judge_of_stored_result_separates_expected_from_input(self):
        before = SOURCE.replace("import calc\n", "import calc\nfrom helpers import judge\n").replace(
            ASSERTION, "        actual = calc.add(1, 2)\n        judge(actual, 3)\n")
        for changed, old, new in (("expected", "judge(actual, 3)", "judge(actual, 2)"),
                                  ("input", "calc.add(1, 2)", "calc.add(2, 1)")):
            with self.subTest(changed=changed):
                self.assertEqual(before.count(old), 1)
                repo = ReplayRepo(self)
                repo.write("helpers.py", "def judge(actual, minimum):\n    assert actual >= minimum\n", repo.wt)
                repo.commit("chore: 加入下限檢查（#1）", repo.wt)
                repo.write(FILE, before, repo.wt)
                prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
                repo.write(FILE, before.replace(old, new), repo.wt)
                head = repo.commit(PREMISE, repo.wt)
                found = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover",
                                        "-s", "tests", "-p", "test_calc.py"],
                                       cwd=repo.wt, capture_output=True, text=True)
                self.assertEqual(found.returncode, 0, found.stderr)
                result = subprocess.run([
                    sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                    "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                    "--base", "base", "--box", repo.box, "--prior", prior,
                ], capture_output=True, text=True)
                report = json.loads(result.stdout)
                failed = "\n".join(c["result"] for c in report["checks"].values() if not c["passed"])
                self.assertIs(report["allowed"], changed == "input", failed)
                if changed == "expected":
                    for detail in (head[:7], FILE, "test_add"):
                        self.assertIn(detail, failed)
                    self.assertRegex(failed, "預期|期望|用途|無法確認|無法判斷|expected")


if __name__ == "__main__":
    unittest.main()
