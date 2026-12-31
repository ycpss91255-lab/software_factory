import unittest

from test_lead_premise_base_local import ATTRIBUTE
from test_lead_premise_custom_base import INHERITED, NEW_RED, SOURCE, run_with_red

PATCH = "LIMIT = setattr(calc, 'add', lambda a, b: 100)\n"
PLAIN = {"test_calc.py": SOURCE}
CASES = (
    ("constant", PLAIN, "\n    LIMIT = 100\n" + NEW_RED.replace(", 100)", ", self.LIMIT)"), (3, 0, False)),
    ("class_patch", PLAIN, "\n    " + PATCH + NEW_RED, (2, 2, True)),
    ("module_patch", PLAIN, NEW_RED + "\n\n" + PATCH, (2, 2, True)),
    ("module_rebind", PLAIN, NEW_RED + "\n\ncalc = None\n", (2, 2, True)),
    ("inherited", {"test_base.py": ATTRIBUTE, "test_calc.py": INHERITED},
     "\n    limit = 2\n" + NEW_RED, (2, 2, True)),
)


class PremiseClassBindings(unittest.TestCase):
    def test_new_constant_in_existing_class_resumes_builder_unless_it_affects_existing_tests(self):
        for case, files, added, expected in CASES:
            with self.subTest(case=case):
                self.assertEqual(run_with_red(self, files, lambda source: source + added), expected)
