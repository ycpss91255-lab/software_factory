import unittest

import _paths  # noqa: F401
import policy  # noqa: E402
from test_policy import CTX  # noqa: E402


class InteractiveCommitTest(unittest.TestCase):
    def test_interactive_commit_denied_with_message_alternative(self):
        pol = policy.load()
        for cmd in ("git commit", "git commit -a"):
            with self.subTest(cmd=cmd):
                verdict, reason = policy.decide_command(pol, "admin", cmd, CTX)
                self.assertEqual(verdict, "deny")
                self.assertRegex(reason, r"git commit\s+-(?:m|F)\b")
