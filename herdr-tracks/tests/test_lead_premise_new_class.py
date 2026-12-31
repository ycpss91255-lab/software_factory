import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val

NEW_CLASS = ("\n\nclass LimitTest(unittest.TestCase):\n"
             "    def setUp(self):\n"
             "        self.limit = 100\n\n"
             "    def test_limit(self):\n"
             "        self.assertEqual(calc.add(100, 1), self.limit)\n")


class PremiseNewClass(unittest.TestCase):
    def test_new_red_class_with_own_fixture_resumes_builder(self):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        dispatch = flow.dispatch

        def respond(argv):
            if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                path.write_text(path.read_text(encoding="utf-8") + NEW_CLASS, encoding="utf-8")
                flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
            return dispatch(argv)

        flow.dispatch = respond
        result, _ = flow.by_reviewer()
        self.assertTrue(flow.adjusted)
        self.assertEqual(names(flow.drive).count(premise.BUILDER), 3, result)
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
        self.assertFalse(state.get("premise_pending"))
