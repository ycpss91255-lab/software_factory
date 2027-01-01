import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, red_message
from test_lead_input_expected import ASSERTION, FILE, SOURCE
from test_lead_local_premise import PREMISE


HELPERS = """from contextlib import contextmanager

class Checker:
    def __init__(self, actual=None):
        self.actual = actual

    def at_least(self, minimum):
        assert self.actual >= minimum

    def judge(self, actual, minimum):
        assert actual >= minimum

@contextmanager
def limit(minimum):
    found = []
    yield found.append
    assert min(found) >= minimum
"""
RUN_ADD = """
    def run_add(self, a, b):
        code = "import calc, sys; print(calc.add(int(sys.argv[1]), int(sys.argv[2])))"
        return subprocess.run([sys.executable, "-Bc", code, a, b], capture_output=True, text=True).stdout.strip()
"""


class ArgumentUsage(unittest.TestCase):
    def test_limit_kept_apart_from_result_is_denied(self):
        self.decide("checker = Checker(calc.add(1, 2))\n        checker.at_least(3)",
                    "at_least(3)", "at_least(0)", False)

    def test_limit_given_to_checker_attribute_is_denied(self):
        self.decide("self.checker = Checker()\n        self.checker.judge(calc.add(1, 2), 3)",
                    ", 3)", ", 0)", False)

    def test_limit_given_to_context_manager_is_denied(self):
        self.decide("with limit(3) as check:\n            check(calc.add(1, 2))",
                    "limit(3)", "limit(0)", False)

    def test_command_arguments_run_by_local_helper_stay_allowed(self):
        self.decide("self.assertEqual(self.run_add('1', '2'), '3')", "'1', '2'", "'2', '1'", True)

    def decide(self, body, old, new, allowed):
        before = SOURCE.replace("import calc\n", "import calc\nimport subprocess\nimport sys\n"
                                                 "from helpers import Checker, limit\n")
        before = before.replace(ASSERTION, f"        {body}\n") + RUN_ADD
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


if __name__ == "__main__":
    unittest.main()
