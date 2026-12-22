import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute


class IndirectAssertions(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_removing_indirect_assertion_is_denied(self):
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: base.NEW}, EVIDENCE, True)
        for case, setup, call in (
            ("chain", "        first = self.assertTrue\n        check = first\n", "        check(value)\n"),
            ("tuple", "        check, other = self.assertTrue, self.assertFalse\n", "        check(value)\n"),
            ("walrus", "", "        (check := self.assertTrue)(value)\n"),
            ("getattr", "", "        getattr(self, 'assertTrue')(value)\n"),
            ("loop", "", "        for check in (self.assertTrue,):\n            check(value)\n"),
        ):
            with self.subTest(case=case):
                after = base.OLD.replace("        pass\n", "        value = True\n" + setup)
                before = after + call
                for source, failures in ((before, 1), (after, 0)):
                    self.assertTrue(execute(source).wasSuccessful())
                    broken = source.replace("value = True", "value = False")
                    self.assertEqual(len(execute(broken).failures), failures)
                self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)


if __name__ == "__main__":
    unittest.main()
