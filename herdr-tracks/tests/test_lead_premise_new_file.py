import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, TEST_CALC, red_message
from test_red_by_tester_chain import names, val


class PremiseNewFile(unittest.TestCase):
    def test_new_file_inheriting_existing_base_resumes_builder(self):
        from test_lead_premise_custom_base import BASE, NEW_RED

        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch, push = flow.dispatch, flow.push

        def plant():
            if len(flow.drive.tasks[premise.BUILDER]) == 1:
                (flow.root / "tests/test_base.py").write_text(BASE, encoding="utf-8")
                flow.git("add", "tests/test_base.py")
                flow.git("commit", "-q", "-m", "test(calc): premise — 準備基底（#1）\n\n原因：共用測試基底。")
            push()

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                source = ("import os, sys\n"
                          "sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))\n"
                          "import calc\nfrom test_base import CalcBase\n\n\nclass LimitTest(CalcBase):" + NEW_RED)
                (flow.root / "tests/test_limit.py").write_text(source, encoding="utf-8")
                flow.git("add", "tests/test_limit.py")
                command = DISCOVER.replace("test_calc.py", "test_limit.py")
                flow.git("commit", "-q", "-m", red_message(command, "FAIL: test_limit"))
            return dispatch(argv)

        flow.dispatch, flow.push = respond, plant
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
        self.assertEqual((names(flow.drive).count(premise.BUILDER), lead_run.exit_code(result["status"]),
                          bool(state.get("premise_pending"))), (3, 0, False))

    def test_new_red_in_new_test_file_resumes_builder(self):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                source = TEST_CALC.format(a=100, b=1, want=100).replace("test_add", "test_limit")
                (flow.root / "tests/test_limit.py").write_text(source, encoding="utf-8")
                flow.git("add", "tests/test_limit.py")
                command = DISCOVER.replace("test_calc.py", "test_limit.py")
                flow.git("commit", "-q", "-m", red_message(command, "FAIL: test_limit"))
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
        self.assertFalse(state.get("premise_pending"))


if __name__ == "__main__":
    unittest.main()
