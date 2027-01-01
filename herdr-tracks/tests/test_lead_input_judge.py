import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import FILE, SOURCE
from test_lead_local_premise import PREMISE


class ImportedJudge(unittest.TestCase):
    def test_changed_expected_argument_is_denied_and_located(self):
        before = SOURCE.replace("import calc\n", "import calc\nfrom helpers import judge\n").replace(
            "self.assertEqual", "judge")
        for replacement in ("calc.add(1, 2), 2", "calc.add(2, 2), 4"):
            with self.subTest(replacement=replacement):
                repo = ReplayRepo(self)
                repo.write("helpers.py", "def judge(actual, minimum):\n    assert actual >= minimum\n", repo.wt)
                repo.commit("chore: 加入下限檢查（#1）", repo.wt)
                repo.write(FILE, before, repo.wt)
                prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
                self.check_case(repo)
                repo.write(FILE, before.replace("calc.add(1, 2), 3", replacement), repo.wt)
                head = repo.commit(PREMISE, repo.wt)
                self.check_case(repo)
                result = subprocess.run([
                    sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                    "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                    "--base", "base", "--box", repo.box, "--prior", prior,
                ], capture_output=True, text=True)
                report = json.loads(result.stdout)
                failed = "\n".join(c["result"] for c in report["checks"].values() if not c["passed"])
                self.assertIs(report["allowed"], False, failed)
                for detail in (head[:7], FILE, "test_add"):
                    self.assertIn(detail, failed)
                self.assertRegex(failed, "預期|期望|用途|無法確認|無法判斷|expected")

    def check_case(self, repo):
        result = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover",
                                 "-s", "tests", "-p", "test_calc.py"],
                                cwd=repo.wt, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
