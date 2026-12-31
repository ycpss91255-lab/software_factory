import unittest

from test_lead_premise_custom_base import BASE, INHERITED, NEW_RED, run_with_red

LOCAL = BASE + "\n    def two(self):\n        test_limit = 2\n        return test_limit\n"
ATTRIBUTE = BASE + "\n    limit = 1\n\n    def tearDown(self):\n        self.assertEqual(self.limit, 1)\n"
OVERRIDE = "\n    def limit(self):\n        return 2\n"


class PremiseBaseLocal(unittest.TestCase):
    def test_only_class_level_names_of_imported_base_count_as_overridden(self):
        for case, base, added, expected in (
            ("method_local", LOCAL, NEW_RED, (3, 0, False)),
            ("class_attribute", ATTRIBUTE, OVERRIDE + NEW_RED, (2, 2, True)),
        ):
            with self.subTest(case=case):
                files = {"test_base.py": base, "test_calc.py": INHERITED}
                self.assertEqual(run_with_red(self, files, lambda source: source + added), expected)
