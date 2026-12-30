import unittest

from test_lead_premise_custom_base import NEW_RED, SOURCE, run_with_red

SHARED = ("import unittest\n\n\nclass Shared(unittest.TestCase):\n"
          "    def one(self):\n        return 1\n\n"
          "    def test_shared(self):\n        self.assertEqual(self.one(), 1)\n")
LOCAL = "class Local(unittest.TestCase):\n    pass\n"
CALC = SOURCE.replace("class CalcTest(unittest.TestCase):",
                      "from support import Shared\n\n\n" + LOCAL + "\n\nclass CalcTest(Local, Shared):")


class PremiseMethodResolution(unittest.TestCase):
    def test_new_mixin_method_shadowing_shared_test_dependency_stops_builder(self):
        def change(source):
            return source.replace(LOCAL, LOCAL + "\n    def one(self):\n        return 2\n") + NEW_RED

        files = {"support.py": SHARED, "test_calc.py": CALC}
        self.assertEqual(run_with_red(self, files, change), (2, 2, True))

    def test_new_method_shadowing_shared_dependency_in_another_file_stops_builder(self):
        files = {
            "test_calc.py": SOURCE + "\n\n" + LOCAL,
            "test_other.py": ("from test_calc import Local\n" + SHARED +
                              "\n\nclass OtherTest(Local, Shared):\n    pass\n"),
        }

        def change(source):
            return source + "\n    def one(self):\n        return 2\n" + NEW_RED

        self.assertEqual(run_with_red(self, files, change), (2, 2, True))

    def test_new_method_not_shadowing_subclass_in_another_file_resumes_builder(self):
        files = {
            "test_calc.py": SOURCE + "\n\n" + LOCAL,
            "test_other.py": ("from test_calc import Local\n" + SHARED +
                              "\n\nclass OtherTest(Local, Shared):\n    pass\n"),
        }

        def change(source):
            return source + "\n    def two(self):\n        return 2\n" + NEW_RED

        self.assertEqual(run_with_red(self, files, change), (3, 0, False))
