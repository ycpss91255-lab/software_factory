import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message
from test_lead_local_premise import PREMISE

FILE = "tests/test_calc.py"
SOURCE = TEST_CALC.format(a=1, b=2, want=3)
ASSERTION = "        self.assertEqual(calc.add(1, 2), 3)\n"


def adjust(case, before, after):
    repo = ReplayRepo(case)
    repo.write(FILE, before, repo.wt)
    prior = repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
    repo.write(FILE, after, repo.wt)
    head = repo.commit(PREMISE, repo.wt)
    found = subprocess.run([sys.executable, "-I", "-m", "unittest", "discover", "-s", "tests", "-p", "test_calc.py"],
                           cwd=repo.wt, capture_output=True, text=True)
    case.assertEqual(found.returncode, 0, found.stderr)
    repo.git("clean", "-qfdx", cwd=repo.wt)
    result = subprocess.run([sys.executable, "-I", str(Path(_paths._ROOT) / "use/lead_decision.py"),
                             "--category", "strengthen_tests", "--worktree", repo.wt, "--branch", "topic",
                             "--base", "base", "--box", repo.box, "--prior", prior],
                            capture_output=True, text=True)
    report = json.loads(result.stdout)
    failed = "\n".join(f"{key} {check['result']}" for key, check in report["checks"].items() if not check["passed"])
    return report["allowed"], failed, head


class ExpectedValues(unittest.TestCase):
    def test_passing_change_to_expected_value_is_denied_and_located(self):
        bound = "        self.assertGreaterEqual(calc.add(1, 2), want)\n"
        rows = ("        for a, b, want in ((1, 2, 3),):\n"
                "            self.assertGreaterEqual(calc.add(a, b), want)\n")
        for name, before, old, new in (
            ("input_and_expected", SOURCE, "calc.add(1, 2), 3", "calc.add(2, 2), 4"),
            ("constant", SOURCE.replace("import calc\n", "import calc\n\nWANT = 3\n").replace(
                ASSERTION, bound.replace("want", "WANT")), "WANT = 3", "WANT = 0"),
            ("local", SOURCE.replace(ASSERTION, "        want = 3\n" + bound), "want = 3", "want = 0"),
            ("table", SOURCE.replace(ASSERTION, rows), "(1, 2, 3)", "(1, 2, 0)"),
        ):
            with self.subTest(name=name):
                self.assertEqual(before.count(old), 1)
                allowed, failed, head = adjust(self, before, before.replace(old, new))
                self.assertIs(allowed, False)
                for text in (head[:7], FILE, "test_add"):
                    self.assertIn(text, failed)
                self.assertRegex(failed.lower(), "預期|期望|expected")

    def test_passing_change_to_expected_mock_call_is_denied_and_located(self):
        before = SOURCE.replace("import calc\n", "import calc\nfrom unittest.mock import Mock, call\n") + (
            "        probe = Mock()\n"
            "        probe(calc.add(1, 2))\n"
            "        self.assertNotIn(call(4), probe.mock_calls)\n")
        allowed, failed, head = adjust(self, before, before.replace("call(4)", "call(9)"))
        self.assertIs(allowed, False)
        for text in (head[:7], FILE, "test_add"):
            self.assertIn(text, failed)
        self.assertRegex(failed.lower(), "預期|期望|expected")


if __name__ == "__main__":
    unittest.main()
