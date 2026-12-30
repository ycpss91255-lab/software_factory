import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, TEST_CALC, red_message
from test_red_by_tester_chain import names, val


class PremiseNewFile(unittest.TestCase):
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
