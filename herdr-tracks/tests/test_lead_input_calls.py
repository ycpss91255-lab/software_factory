import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import ASSERTION, FILE, SOURCE
from test_lead_local_premise import PREMISE


HELPERS = """import calc

class Total(int):
    pass

def run_case(a, b, expected):
    assert calc.add(a, b) >= expected

class Checker:
    def judge(self, actual, minimum):
        assert actual >= minimum
"""


class ImportedCalls(unittest.TestCase):
    def test_attribute_results_do_not_hide_expected_limit_changes(self):
        setup = "account = Account()\n        account.deposit(5)\n        "
        calc = """def add(a, b):
    return a + b

TOTAL = add(1, 2)

class Account:
    balance = 0

    def deposit(self, amount):
        self.balance = add(self.balance, amount)
"""
        helpers = """def money(value):
    return int(value)

def within(actual, minimum):
    return actual >= minimum
"""
        for body, old, new in (
            (setup + "self.assertGreaterEqual(account.balance, money(5))", "money(5)", "money(0)"),
            ("self.assertGreaterEqual(calc.TOTAL, money(3))", "money(3)", "money(0)"),
            (setup + "self.assertTrue(within(account.balance, 5))", ", 5)", ", 0)"),
        ):
            with self.subTest(body=body):
                before = SOURCE.replace("import calc\n", "import calc\nfrom calc import Account\n"
                                        "from helpers import money, within\n")
                before = before.replace(ASSERTION, f"        {body}\n")
                self.assertEqual(before.count(old), 1)
                repo = ReplayRepo(self)
                repo.write("helpers.py", helpers, repo.wt)
                repo.write("calc.py", calc.replace("return a + b", "return 0"), repo.wt)
                repo.commit("chore: 加入帳戶與下限檢查工具（#1）", repo.wt)
                repo.write(FILE, before, repo.wt)
                red = repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt)
                prior = repo.green(red, body=calc)
                self.check_case(repo)
                repo.write(FILE, before.replace(old, new), repo.wt)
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

    def test_expected_limit_changes_are_located_but_add_inputs_are_allowed(self):
        comparison = "self.assertGreaterEqual(calc.add(1, 2), Total(3))"
        method = "checker = Checker()\n        checker.judge(calc.add(1, 2), 3)"
        for body, old, new, allowed in (
            (comparison, "Total(3)", "Total(0)", False),
            ("run_case(1, 2, expected=3)", "expected=3", "expected=0", False),
            (method, ", 3)", ", 0)", False),
            (comparison, "calc.add(1, 2)", "calc.add(2, 1)", True),
            (method, "calc.add(1, 2)", "calc.add(2, 1)", True),
        ):
            with self.subTest(body=body, change=new):
                before = SOURCE.replace("import calc\n", "import calc\nfrom helpers import Checker, Total, run_case\n")
                before = before.replace(ASSERTION, f"        {body}\n")
                self.assertEqual(before.count(old), 1)
                repo = ReplayRepo(self)
                repo.write("helpers.py", HELPERS, repo.wt)
                repo.commit("chore: 加入下限檢查工具（#1）", repo.wt)
                repo.write(FILE, before, repo.wt)
                prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
                self.check_case(repo)
                repo.write(FILE, before.replace(old, new), repo.wt)
                head = repo.commit(PREMISE, repo.wt)
                self.check_case(repo)
                result = subprocess.run([
                    sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                    "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                    "--base", "base", "--box", repo.box, "--prior", prior,
                ], capture_output=True, text=True)
                report = json.loads(result.stdout)
                failed = "\n".join(c["result"] for c in report["checks"].values() if not c["passed"])
                self.assertIs(report["allowed"], allowed, failed)
                if not allowed:
                    for detail in (head[:7], FILE, "test_add"):
                        self.assertIn(detail, failed)
                    self.assertRegex(failed, "預期|期望|用途|無法確認|無法判斷|expected")

    def check_case(self, repo):
        result = subprocess.run([sys.executable, "-I", "-B", "-m", "unittest", "discover",
                                 "-s", "tests", "-p", "test_calc.py"],
                                cwd=repo.wt, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Ran 1 test", result.stderr)
