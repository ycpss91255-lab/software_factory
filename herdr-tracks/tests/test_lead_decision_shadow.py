import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute

EMPTY = "    def test_path(self):\n        pass\n"


class ShadowedAssertions(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_redefinition_that_discards_assertions_is_denied(self):
        for case, extra, allowed in (
            ("separate", "\nclass More(unittest.TestCase):\n" + EMPTY, True),
            ("method", "\n" + EMPTY, False),
            ("class", "\nclass Paths(unittest.TestCase):\n" + EMPTY + "\n    def test_other(self):\n        pass\n", False),
        ):
            with self.subTest(case=case):
                source = base.NEW + extra
                broken = source.replace("Path('a').name", "Path('b').name")
                self.assertEqual(len(execute(broken).failures), 1 if allowed else 0)
                self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, allowed)


if __name__ == "__main__":
    unittest.main()
