import unittest

from test_lead_premise_custom_base import BASE, INHERITED, NEW_RED, SOURCE, run_with_red

USES_ONE = "\n    def tearDown(self):\n        self.assertEqual(self.one(), 1)\n"
OVERRIDE = "\n    def one(self):\n        return 2\n"
MIXIN = "class Shared:\n    def one(self):\n        return 1\n\n\n"
MIXED = (SOURCE.replace("class CalcTest(unittest.TestCase)", MIXIN + "class CalcTest(Shared, unittest.TestCase)")
         + USES_ONE)
QUALIFIED = (INHERITED.replace("from test_base import CalcBase", "import test_base")
             .replace("(CalcBase)", "(test_base.CalcBase)"))


class PremiseBaseForms(unittest.TestCase):
    def test_new_red_follows_inherited_names_for_mixin_and_module_qualified_bases(self):
        for form, files in (
            ("mixin", {"test_calc.py": MIXED}),
            ("qualified", {"test_base.py": BASE + USES_ONE, "test_calc.py": QUALIFIED}),
        ):
            for case, added, expected in (
                ("new_red", NEW_RED, (3, 0, False)),
                ("override", OVERRIDE + NEW_RED, (2, 2, True)),
            ):
                with self.subTest(form=form, case=case):
                    self.assertEqual(run_with_red(self, files, lambda source: source + added), expected)
