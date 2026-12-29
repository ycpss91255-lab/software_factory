import unittest

from test_go_build_lint import BUILD
from test_go_replay import replay


class GoUnicodeReplay(unittest.TestCase):
    def test_unicode_symbol_identity(self):
        for prefix in ("pkg.", ""):
            summary = BUILD.replace("Sum", prefix + "加法")
            for symbol in ("加法", "減法"):
                with self.subTest(prefix=prefix, symbol=symbol):
                    actual = BUILD.replace("Sum", prefix + symbol)
                    status, output, calls = replay(self, summary, actual)
                    self.assertTrue(calls, output)
                    self.assertEqual(status == 0, symbol == "加法", output)
