import unittest

import _paths  # noqa: F401
import policy  # noqa: E402
from test_policy import CTX  # noqa: E402


class InteractiveAddRolesTest(unittest.TestCase):
    def test_interactive_add_denied_for_every_role_that_can_add(self):
        pol = policy.load()
        for role in ("admin", "lead", "supervisor", "builder", "test_writer"):
            for cmd in ("git add -p", "git add --patch", "git add -i", "git -C . add -p"):
                with self.subTest(role=role, cmd=cmd):
                    verdict, reason = policy.decide_command(pol, role, cmd, CTX)
                    self.assertEqual(verdict, "deny")
                    self.assertRegex(reason, r"git add\s+(?!-)\S+")


class InteractiveCommitRolesTest(unittest.TestCase):
    def test_interactive_commit_denied_for_admin_and_supervisor(self):
        pol = policy.load()
        for role in ("admin", "supervisor"):
            for cmd in ("git commit", "git commit -a"):
                with self.subTest(role=role, cmd=cmd):
                    verdict, reason = policy.decide_command(pol, role, cmd, CTX)
                    self.assertEqual(verdict, "deny")
                    self.assertRegex(reason, r"git commit\s+-(?:m|F)\b")
