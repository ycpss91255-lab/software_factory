import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute


class SkipFlag(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_runtime_outcomes_must_preserve_passing_tests(self):
        stronger = base.OLD.replace("        pass", "        self.assertEqual(Path('a').name, 'a')")
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: stronger}, EVIDENCE, True)
        for case, source, expected in (
            ("setattr", base.NEW + "\nsetattr(Paths.test_other, '__unittest_skip__', True)\n", (2, 1, 0)),
            ("getattr", base.NEW.replace("        pass", "        getattr(self, 'skipTest')('x')"), (2, 1, 0)),
            ("expected_failure", base.NEW.replace("        pass", "        self.assertEqual(1, 2)")
             + "\nPaths.test_other.__unittest_expecting_failure__ = True\n", (2, 0, 1)),
            ("delattr", base.NEW + "\ndelattr(Paths, 'test_other')\n", (1, 0, 0)),
        ):
            with self.subTest(case=case):
                result = execute(source)
                self.assertTrue(result.wasSuccessful())
                self.assertEqual((result.testsRun, len(result.skipped), len(result.expectedFailures)), expected)
                self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, False)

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
