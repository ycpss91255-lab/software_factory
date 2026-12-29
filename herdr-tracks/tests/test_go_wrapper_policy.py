import unittest

from test_go_lint import INVALID
from test_go_policy import ROLES, verdict

CONFIG = '[test]\ngo_command = ["just", "test", "go-path"]\n'
PREFIX = "just test go-path "


class GoWrapperPolicy(unittest.TestCase):
    def test_allow_wrapper(self):
        for role in ROLES:
            with self.subTest(role=role):
                self.assertEqual(verdict(role, PREFIX + "./calc -run TestSum", CONFIG), "allow")

    def test_restrict_wrapper(self):
        for role in ROLES:
            with self.subTest(role=role):
                self.assertIn(verdict(role, PREFIX + "./calc"), ("deny", "uncovered"))
            for args in INVALID:
                with self.subTest(role=role, args=args):
                    self.assertIn(verdict(role, PREFIX + args, CONFIG), ("deny", "uncovered"))
