import unittest

from test_lead_premise_custom_base import BASE, INHERITED, NEW_RED, SOURCE, run_with_red

SUPPORT = ("class Source:\n    def total(self):\n        return self.amount() + 1\n\n"
           "    def amount(self):\n        return 2\n")
FAKE = "class Fake(Source):\n    label = 'fake'\n"
HELPER = (SOURCE.replace("import calc\n", "import calc\nfrom support import Source\n\n\n" + FAKE)
          + "\n    def test_total(self):\n        self.assertEqual(Fake().total(), 3)\n")
SHARED = BASE + "\n    def tearDown(self):\n        self.assertEqual(self.one(), 1)\n"


class PremiseBaseOverride(unittest.TestCase):
    def test_new_method_overriding_imported_base_keeps_builder_stopped(self):
        for case, files, change in (
            ("helper", {"support.py": SUPPORT, "test_calc.py": HELPER},
             lambda source: source.replace(FAKE, FAKE + "\n    def amount(self):\n        return 0\n") + NEW_RED),
            ("test_class", {"test_base.py": SHARED, "test_calc.py": INHERITED},
             lambda source: source + "\n    def one(self):\n        return 2\n" + NEW_RED),
        ):
            with self.subTest(case=case):
                self.assertEqual(run_with_red(self, files, change), (2, 2, True))
