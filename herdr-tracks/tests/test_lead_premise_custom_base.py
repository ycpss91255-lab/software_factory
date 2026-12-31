import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, TEST_CALC, red_message
from test_red_by_tester_chain import names, val

NEW_RED = "\n    def test_limit(self):\n        self.assertEqual(calc.add(100, 1), 100)\n"
SOURCE = TEST_CALC.format(a=1, b=2, want=3)
BASE = "import unittest\n\n\nclass CalcBase(unittest.TestCase):\n    def one(self):\n        return 1\n"
INHERITED = (SOURCE.replace("import calc\n", "import calc\nfrom test_base import CalcBase\n")
             .replace("(unittest.TestCase)", "(CalcBase)"))
LOCAL_NAME = SOURCE + "\n    def test_pairs(self):\n        tests = [(0, 1)]\n        self.assertEqual(len(tests), 1)\n"


def run_with_red(case, files, change):
    flow = premise.LocalPremiseTest()
    case.addCleanup(flow.doCleanups)
    dispatch, push = flow.dispatch, flow.push

    def plant():
        if len(flow.drive.tasks[premise.BUILDER]) == 1:
            for name, text in files.items():
                (flow.root / "tests" / name).write_text(text, encoding="utf-8")
            flow.git("add", "tests")
            flow.git("commit", "-q", "-m", "test(calc): premise — 準備既有測試（#1）\n\n原因：準備既有測試。")
        push()

    def respond(argv):
        if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
            flow.adjusted = True
            path = flow.root / "tests/test_calc.py"
            source = path.read_text(encoding="utf-8")
            case.assertEqual(source, files["test_calc.py"])
            path.write_text(change(source), encoding="utf-8")
            flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
        return dispatch(argv)

    flow.dispatch, flow.push = respond, plant
    result, _ = flow.by_reviewer()
    case.assertTrue(flow.adjusted)
    state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
    return (names(flow.drive).count(premise.BUILDER), lead_run.exit_code(result["status"]),
            bool(state.get("premise_pending")))


class PremiseCustomBase(unittest.TestCase):
    def test_new_red_in_common_existing_test_layout_resumes_builder(self):
        for case, files in (
            ("imported_base", {"test_base.py": BASE, "test_calc.py": INHERITED}),
            ("local_name", {"test_calc.py": LOCAL_NAME}),
        ):
            with self.subTest(case=case):
                self.assertEqual(run_with_red(self, files, lambda source: source + NEW_RED), (3, 0, False))
