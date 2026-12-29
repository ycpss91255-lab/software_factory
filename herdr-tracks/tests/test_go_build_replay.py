import unittest

from test_go_build_lint import BUILD, UNDEFINED
from test_go_replay import replay


class GoBuildReplay(unittest.TestCase):
    def test_same_file_and_symbol(self):
        for actual in (BUILD, BUILD.replace(":5:8:", ":9:3:")):
            with self.subTest(actual=actual):
                status, output, _ = replay(self, BUILD, actual)
                self.assertEqual(status, 0, output)

    def test_unrelated_build_failure(self):
        for actual in (BUILD.replace("Sum", "SumAll"), BUILD.replace("sum_test", "other_test"),
                       BUILD.replace("calc/", "other/"), UNDEFINED):
            with self.subTest(actual=actual):
                status, output, _ = replay(self, BUILD, actual)
                self.assertNotEqual(status, 0, output)
