import os
import unittest

import _paths
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val


class PremiseHelpers(unittest.TestCase):
    def test_dispatch_depends_on_whether_additions_affect_existing_tests(self):
        for case, expression, extra, resume in (
            ("function", "limit()", "\ndef limit():\n    return 100\n", True),
            ("method", "self.limit()", "\n    def limit(self):\n        return 100\n", True),
            ("shadow", "100", "\ndef calc():\n    return 100\n", False),
            ("fixture", "100", "\n    def setUp(self):\n        self.skipTest('skip')\n", False),
            ("statement", "100", "\ncalc.add = lambda a, b: 100\n", False),
        ):
            with self.subTest(case=case):
                flow = premise.LocalPremiseTest()
                self.addCleanup(flow.doCleanups)
                dispatch = flow.dispatch

                def respond(argv):
                    if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                        flow.adjusted = True
                        path = flow.root / "tests/test_calc.py"
                        source = path.read_text(encoding="utf-8")
                        source += ("\n    def test_limit(self):\n"
                                   f"        self.assertEqual(calc.add(100, 1), {expression})\n")
                        path.write_text(source + extra, encoding="utf-8")
                        flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
                    return dispatch(argv)

                flow.dispatch = respond
                result, _ = flow.by_reviewer()
                self.assertTrue(flow.adjusted)
                self.assertEqual(names(flow.drive).count(premise.BUILDER), 3 if resume else 2, result)
                self.assertEqual(lead_run.exit_code(result["status"]), 0 if resume else 2, result)
                state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
                self.assertEqual(bool(state.get("premise_pending")), not resume)
