import unittest

from test_lead_premise_custom_base import NEW_RED, SOURCE, run_with_red


class PremiseBindings(unittest.TestCase):
    def test_new_red_with_independent_module_bindings_resumes_builder(self):
        for definition, expected in (
            ("LIMIT = 100", "LIMIT"),
            ("class Limits:\n    def maximum(self):\n        return 100", "Limits().maximum()"),
        ):
            with self.subTest(expected=expected):
                red = NEW_RED.replace(", 100)", f", {expected})")
                result = run_with_red(self, {"test_calc.py": SOURCE},
                                      lambda source: source + red + "\n\n" + definition + "\n")
                self.assertEqual(result, (3, 0, False))
