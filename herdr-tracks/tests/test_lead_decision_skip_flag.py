import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute


class SkipFlag(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_skip_flag_without_decorator_is_a_new_skip(self):
        self.assertEqual(len(execute(base.NEW).skipped), 0)
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: base.NEW}, EVIDENCE, True)
        for case, source in (
            ("class", base.NEW.replace("    def test_path", "    __unittest_skip__ = True\n\n    def test_path")),
            ("method", base.NEW + "\n    test_other.__unittest_skip__ = True\n"),
        ):
            with self.subTest(case=case):
                self.assertGreater(len(execute(source).skipped), 0)
                self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, False)


if __name__ == "__main__":
    unittest.main()
