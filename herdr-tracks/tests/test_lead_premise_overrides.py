import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val

NEW_RED = "\n    def test_limit(self):\n        self.assertEqual(calc.add(100, 1), 100)\n"


class PremiseOverrides(unittest.TestCase):
    def test_new_definitions_that_change_existing_tests_keep_builder_stopped(self):
        for case, extra in (
            ("assertion", "\n    def assertEqual(self, *args):\n        pass\n"),
            ("module_hook", "\ndef setUpModule():\n    raise unittest.SkipTest('skip')\n"),
            ("load_tests", "\ndef load_tests(loader, tests, pattern):\n    return unittest.TestSuite()\n"),
            ("default", "\ndef limit(value=setattr(calc, 'add', lambda a, b: 100)):\n    return value\n"),
        ):
            with self.subTest(case=case):
                flow = premise.LocalPremiseTest()
                self.addCleanup(flow.doCleanups)
                dispatch = flow.dispatch

                def respond(argv):
                    if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                        flow.adjusted = True
                        path = flow.root / "tests/test_calc.py"
                        path.write_text(path.read_text(encoding="utf-8") + NEW_RED + extra, encoding="utf-8")
                        flow.git("commit", "-qam", red_message(DISCOVER, "FAIL: test_limit"))
                    return dispatch(argv)

                flow.dispatch = respond
                result, _ = flow.by_reviewer()
                self.assertTrue(flow.adjusted)
                self.assertEqual(names(flow.drive).count(premise.BUILDER), 2, result)
                self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
                self.assertTrue(state.get("premise_pending"))
