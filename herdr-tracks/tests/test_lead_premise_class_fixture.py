import unittest

from test_lead_premise_custom_base import NEW_RED, SOURCE, run_with_red

SETUP = "\n    @classmethod\n    def setUpClass(cls):\n        cls.limit = 100\n"
STATIC = "\n    @staticmethod\n    def limit():\n        return 100\n"
CONSTANT = "\n    LIMIT = 100\n"
PATCH = "\n    LIMIT = setattr(calc, 'add', lambda a, b: 100)\n"


class PremiseClassFixture(unittest.TestCase):
    def test_new_class_with_own_class_level_fixture_resumes_builder_unless_it_changes_product(self):
        for case, body, expected in (
            ("setup_class", SETUP, (3, 0, False)),
            ("staticmethod", STATIC, (3, 0, False)),
            ("constant", CONSTANT, (3, 0, False)),
            ("patch", PATCH, (2, 2, True)),
        ):
            with self.subTest(case=case):
                added = "\n\nclass LimitTest(unittest.TestCase):" + body + NEW_RED
                self.assertEqual(run_with_red(self, {"test_calc.py": SOURCE}, lambda source: source + added),
                                 expected)
