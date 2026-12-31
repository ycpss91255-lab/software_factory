import os
import unittest

import _paths  # noqa: F401
import lead_run
import round_restart
import test_lead_local_premise as premise
from test_accept_replay import DISCOVER, red_message
from test_red_by_tester_chain import names, val

NEW_RED = "\n    def test_limit(self):\n        self.assertEqual(calc.add(100, 1), 100)\n"
OTHER_RED = "\n    def test_floor(self):\n        self.assertEqual(calc.add(-100, -1), -100)\n"
PASSING = "\n    def test_zero(self):\n        self.assertEqual(calc.add(0, 0), 0)\n"


def deleted(source):
    head, _, _ = source.partition("    def test_add(self):\n")
    return [(head.rstrip() + "\n" + NEW_RED, red_message(DISCOVER, "FAIL: test_limit"))]


def inserted_return(source):
    name = "    def test_add(self):\n"
    return [(source.replace(name, name + "        return\n") + NEW_RED, red_message(DISCOVER, "FAIL: test_limit"))]


def edited_later(source):
    first = source + NEW_RED
    return [(first, red_message(DISCOVER, "FAIL: test_limit")),
            (first.replace("calc.add(1, 2)", "calc.add(2, 1)") + OTHER_RED,
             red_message(DISCOVER, "FAIL: test_floor"))]


def mixed_premise(source):
    return [(source + PASSING, "test(calc): premise — 補零值案例（#1）\n\n原因：補既有行為。"),
            (source + PASSING + NEW_RED, red_message(DISCOVER, "FAIL: test_limit"))]


class PremiseRedStops(unittest.TestCase):
    def test_existing_test_changes_or_premise_commit_keep_builder_stopped(self):
        for commits in (deleted, inserted_return, edited_later, mixed_premise):
            with self.subTest(case=commits.__name__):
                flow = premise.LocalPremiseTest()
                self.addCleanup(flow.doCleanups)
                dispatch = flow.dispatch

                def respond(argv):
                    if "test-writer" in val(argv, "--name") and flow.due() and not flow.adjusted:
                        flow.adjusted = True
                        path = flow.root / "tests/test_calc.py"
                        source = path.read_text(encoding="utf-8")
                        self.assertIn("calc.add(1, 2)", source)
                        for text, message in commits(source):
                            path.write_text(text, encoding="utf-8")
                            flow.git("commit", "-qam", message)
                    return dispatch(argv)

                flow.dispatch = respond
                result, _ = flow.by_reviewer()
                self.assertTrue(flow.adjusted)
                self.assertEqual(names(flow.drive).count(premise.BUILDER), 2, result)
                self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                state = round_restart.read_state(os.path.join(flow.tmp, "box"), 7)
                self.assertTrue(state.get("premise_pending"))


if __name__ == "__main__":
    unittest.main()
