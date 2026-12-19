import unittest

import _paths  # noqa: F401
import policy  # noqa: E402
from test_policy import CTX  # noqa: E402


class InteractiveAddAbbreviationTest(unittest.TestCase):
    def test_other_unambiguous_add_abbreviations_denied(self):
        pol = policy.load()
        for cmd in ("git add --ed", "git add --interacti"):
            with self.subTest(cmd=cmd):
                verdict, reason = policy.decide_command(pol, "test_writer", cmd, CTX)
                self.assertEqual(verdict, "deny")
                self.assertRegex(reason, r"git add\s+(?!-)\S+")
