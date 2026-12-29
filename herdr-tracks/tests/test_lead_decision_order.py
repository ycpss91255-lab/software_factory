import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute

HEADER = "import unittest\n\nclass T(unittest.TestCase):\n    def test_path(self):\n"
TRUTH = "        self.assertTrue(True)\n"
EQUAL = "        self.assertEqual(1, 1)\n"
LOOP = "        for item in (1,):\n            self.assertEqual(item, 1)\n"
BRANCH = "        if True:\n            self.assertTrue(True)\n        else:\n            pass\n"
SWAPPED = "        if True:\n            pass\n        else:\n            self.assertTrue(True)\n"


class StatementOrder(unittest.TestCase):
    check = base.DecisionChecks.check

    def verify(self, before, after, allowed):
        for body in (before, after):
            result = execute(HEADER + body)
            self.assertEqual(result.testsRun, 1)
            self.assertTrue(result.wasSuccessful())
        self.check("strengthen_tests", {base.FILE: HEADER + before}, {base.FILE: HEADER + after}, EVIDENCE, allowed)

    def test_existing_statements_keep_content_and_order(self):
        for case, before, after in (
            ("order", TRUTH + EQUAL, EQUAL + TRUTH),
            ("loop_header", LOOP, LOOP.replace("(1,)", "()")),
            ("branch", BRANCH, SWAPPED),
        ):
            with self.subTest(case=case):
                self.verify(before, after, False)

    def test_assignments_change_and_statements_are_inserted(self):
        before = "        unused = 1\n        value = 1\n" + LOOP + TRUTH
        after = "        value = 2\n" + LOOP + "            self.assertEqual(1, 1)\n" + EQUAL + TRUTH
        self.verify(before, after, True)


if __name__ == "__main__":
    unittest.main()
