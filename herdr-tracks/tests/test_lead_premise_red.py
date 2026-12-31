import os
import unittest

import _paths
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val


class PremiseRed(unittest.TestCase):
    def test_only_new_reds_resume_builder_but_existing_test_edits_stop(self):
        for edit in (False, True):
            with self.subTest(edit=edit):
                flow = premise.LocalPremiseTest()
                self.addCleanup(flow.doCleanups)
                dispatch = flow.dispatch

                def respond(argv):
                    if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                        flow.adjusted = True
                        path = flow.root / "tests/test_calc.py"
                        source = path.read_text(encoding="utf-8")
                        if edit:
                            source = source.replace("calc.add(1, 2)", "calc.add(2, 1)")
                        for n in (1, 2):
                            name = f"test_saturate_{n}"
                            source += (f"\n    def {name}(self):\n"
                                       f"        self.assertEqual(calc.add(100, {n}), 100)\n")
                            path.write_text(source, encoding="utf-8")
                            flow.git("commit", "-qam", red_message(DISCOVER, f"FAIL: {name}"))
                    return dispatch(argv)

                flow.dispatch = respond
                result, _ = flow.by_reviewer()
                self.assertTrue(flow.adjusted)
                self.assertEqual(names(flow.drive).count(premise.BUILDER), 2 if edit else 3, result)
                self.assertEqual(lead_run.exit_code(result["status"]), 2 if edit else 0, result)
                state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
                self.assertEqual(bool(state.get("premise_pending")), edit)
