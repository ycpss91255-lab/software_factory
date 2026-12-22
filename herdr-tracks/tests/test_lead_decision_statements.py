import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute


class StatementPreservation(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_existing_calls_must_remain_in_their_block(self):
        for case, binding, call, replacement in (
            ("class_alias", "    check = unittest.TestCase.assertTrue\n", "self.check(True)", ""),
            ("helper", "    def verify(self):\n        self.assertTrue(True)\n", "self.verify()", ""),
            ("moved", "", "self.assertTrue(True)", "        if False:\n            self.assertTrue(True)\n"),
        ):
            with self.subTest(case=case):
                header = "import unittest\n\nclass T(unittest.TestCase):\n" + binding + "    def test_path(self):\n"
                tail = "        self.assertEqual(1, 1)\n"
                before = header + f"        {call}\n" + tail
                after = header + replacement + tail
                for source in (before, after):
                    result = execute(source)
                    self.assertEqual(result.testsRun, 1)
                    self.assertTrue(result.wasSuccessful())
                self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)

    def test_inserting_an_assertion_inside_with_is_allowed(self):
        before = base.OLD.replace("        pass", "        with self.subTest():\n            self.assertTrue(True)")
        after = before + "            self.assertEqual(1, 1)\n"
        self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, True)
