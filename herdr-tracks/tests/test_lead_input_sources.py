import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import ASSERTION, FILE, SOURCE
from test_lead_local_premise import PREMISE


CALC = """def add(a, b):
    return a + b

TOTAL = add(1, 2)
TABLE = {"sum": TOTAL}

class Amount(int):
    def __new__(cls, a, b):
        return super().__new__(cls, add(a, b))
"""
HELPERS = """def money(value):
    return int(value)
"""


class ResultSources(unittest.TestCase):
    def test_imported_or_stored_values_do_not_hide_expected_limit_change(self):
        for body in ("self.assertGreaterEqual(TOTAL, money(3))",
                     "self.assertGreaterEqual(TABLE['sum'], money(3))",
                     "total = calc.TOTAL\n        self.assertGreaterEqual(total, money(3))"):
            with self.subTest(body=body):
                self.denied(body)

    def test_constructed_result_does_not_hide_expected_limit_change(self):
        self.denied("self.assertGreaterEqual(Amount(1, 2), money(3))")

    def denied(self, body):
        before = SOURCE.replace("import calc\n", "import calc\nfrom calc import Amount, TABLE, TOTAL\n"
                                                 "from helpers import money\n")
        before = before.replace(ASSERTION, f"        {body}\n")
        self.assertEqual(before.count("money(3)"), 1)
        repo = ReplayRepo(self)
        repo.write("helpers.py", HELPERS, repo.wt)
        repo.write("calc.py", CALC.replace("return a + b", "return 0"), repo.wt)
        repo.commit("chore: 加入金額下限工具（#1）", repo.wt)
        repo.write(FILE, before, repo.wt)
        prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt), body=CALC)
        self.check_case(repo)
        repo.write(FILE, before.replace("money(3)", "money(0)"), repo.wt)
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


if __name__ == "__main__":
    unittest.main()
