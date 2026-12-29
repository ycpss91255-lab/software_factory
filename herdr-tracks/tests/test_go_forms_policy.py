import unittest

from test_go_forms_lint import INVALID, VALID
from test_go_policy import ROLES, verdict
from test_go_wrapper_policy import CONFIG


class GoFormsPolicy(unittest.TestCase):
    def test_equal_sign_and_order(self):
        for role in ROLES:
            for config in ("", CONFIG):
                for command in VALID:
                    with self.subTest(role=role, config=config, command=command):
                        self.assertEqual(verdict(role, command, config), "allow")

    def test_environment_and_outside_packages(self):
        for role in ROLES:
            for command in INVALID:
                with self.subTest(role=role, command=command):
                    self.assertIn(verdict(role, command), ("deny", "uncovered"))
