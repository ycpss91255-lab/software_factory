import unittest

from test_lead_premise_custom_base import BASE, INHERITED, NEW_RED, run_with_red


class PremiseNewClassBase(unittest.TestCase):
    def test_new_class_in_existing_file_resumes_builder_for_direct_and_custom_base(self):
        files = {"test_base.py": BASE, "test_calc.py": INHERITED}
        for base in ("unittest.TestCase", "CalcBase"):
            with self.subTest(base=base):
                added = f"\n\nclass LimitTest({base}):" + NEW_RED
                self.assertEqual(run_with_red(self, files, lambda source: source + added), (3, 0, False))
