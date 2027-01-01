import shlex
import unittest

import _paths  # noqa: F401
import policy  # noqa: E402


class AnsiQuoteTest(unittest.TestCase):
    def setUp(self):
        self.rules = policy.load()

    def verdict(self, command):
        return policy.decide_command(self.rules, "builder", command, {})[0]

    def test_ansi_quote_boundaries(self):
        denied = "gh pr merge 1 --squash"
        self.assertEqual(self.verdict(denied), "deny")
        self.assertNotEqual(self.verdict("uname -a"), "allow")
        for sep in ("\n", "; ", " && ", " || ", " | "):
            with self.subTest(sep=sep):
                self.assertNotEqual(self.verdict(r"echo $'\''" + sep + "uname -a # '"), "allow")
            for word in (r"$'abc'", r"$'end\\'"):
                command = "echo " + word + sep + denied + " # '"
                with self.subTest(command=command):
                    self.assertEqual(self.verdict(command), "deny")
        with self.subTest(nested=True):
            inner = r"echo $'\''; uname -a # '"
            self.assertNotEqual(self.verdict("bash -c " + shlex.quote(inner)), "allow")
        with self.subTest(unclosed=True):
            self.assertNotEqual(self.verdict(r"echo $'abc\'"), "allow")
        for command in ("echo abc", r"echo 'abc\'", 'echo "abc; git rebase main"'):
            with self.subTest(control=command):
                self.assertEqual(self.verdict(command), "allow")
                self.assertEqual(self.verdict(command + "; " + denied), "deny")

    def test_plain_quote_after_dollar_keeps_boundaries(self):
        for word in (r"$$'\'", r"\$'\'", "\"$'\""):
            command = "echo " + word + "; uname -a # '"
            with self.subTest(command=command):
                self.assertNotEqual(self.verdict(command), "allow")
        script = r"echo $'\'; uname -a # '"
        for shell in ("sh", "dash"):
            with self.subTest(shell=shell):
                self.assertNotEqual(self.verdict(shell + " -c " + shlex.quote(script)), "allow")

    def test_denied_command_after_escaped_ansi_quote(self):
        denied = "gh pr merge 1 --squash"
        self.assertEqual(self.verdict(denied), "deny")
        self.assertEqual(self.verdict("echo '" + denied + "'"), "allow")
        for word in (r"$'\''", r"$'a\'b\'c'", r"$'a\\b\'c\t'", r"$'\'' $'\''"):
            for sep in ("\n", "; ", " && ", " || ", " | "):
                command = "echo " + word + sep + denied + " # '"
                with self.subTest(command=command):
                    self.assertEqual(self.verdict(command), "deny")
            nested = "bash -c " + shlex.quote("echo " + word + "; " + denied + " # '")
            with self.subTest(nested=nested):
                self.assertEqual(self.verdict(nested), "deny")
