import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute

EMPTY = "    def test_path(self):\n        pass\n"


class ShadowedAssertions(unittest.TestCase):
    check = base.DecisionChecks.check

    def test_removing_aliased_assertion_is_denied(self):
        before = base.OLD.replace("        pass\n", """        value = True
        check = self.assertTrue
        check(value)
""")
        after = before.replace("        check(value)\n", "")
        for source in (before, after):
            self.assertTrue(execute(source).wasSuccessful())
        self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)

    def test_moving_skip_between_classes_is_denied(self):
        def source(skipped):
            code = base.OLD
            for owner in ("A", "B"):
                code += f"\nclass {owner}(unittest.TestCase):\n"
                if owner == skipped:
                    code += "    @unittest.skip('x')\n"
                code += "    def test_x(self):\n        pass\n"
            return code

        before, after = source("A"), source("B")
        for code, owner in ((before, "A"), (after, "B")):
            result = execute(code)
            self.assertEqual(result.testsRun, 4)
            self.assertEqual([test.id() for test, _ in result.skipped], [f"sample.{owner}.test_x"])
        self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)

    def test_assertions_stay_in_the_original_class_method(self):
        assertion = "        self.assertEqual(1, 1)\n"
        first = base.OLD + "\nclass A(unittest.TestCase):\n    def test_x(self):\n"
        second = "\nclass B(unittest.TestCase):\n    def test_x(self):\n"
        empty = "        pass\n"
        before = first + assertion + second + empty
        for case, after in (
            ("class", first + empty + second + assertion),
            ("module", first + empty + second + empty + "\ndef test_x(self):\n" + assertion),
        ):
            with self.subTest(case=case):
                self.assertTrue(execute(after).wasSuccessful())
                self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)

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
