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


class InteractiveCommitAbbreviationTest(unittest.TestCase):
    def test_interactive_commit_abbreviations_denied_even_with_message(self):
        pol = policy.load()
        for cmd in ("git commit -m x --patc", "git commit -m x --interact", "git commit -m x --ed"):
            with self.subTest(cmd=cmd):
                verdict, reason = policy.decide_command(pol, "admin", cmd, CTX)
                self.assertEqual(verdict, "deny")
                self.assertRegex(reason, r"git commit\s+-(?:m|F)\b")


class OptionTerminatorTest(unittest.TestCase):
    def test_only_options_before_double_dash_are_interactive(self):
        pol = policy.load()
        for cmd, expected in (("git add --patc -- AGENTS.md", "deny"),
                              ("git add -- --patc", "allow"),
                              ("git add -- -p", "allow")):
            with self.subTest(cmd=cmd):
                verdict, _ = policy.decide_command(pol, "test_writer", cmd, CTX)
                self.assertEqual(verdict, expected)
