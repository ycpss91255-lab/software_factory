import unittest

import _paths  # noqa: F401
import policy
from test_policy_test_commands import CTX, ROLES, WT


class SuitePolicyTest(unittest.TestCase):
    def test_partial_run_keeps_warning_protection_without_requiring_full_suite(self):
        rules = policy.load()
        command = "python3 -I -m unittest discover -s herdr-tracks/tests -p test_gates.py"
        for role in ROLES:
            with self.subTest(role=role):
                self.assertEqual(policy.decide_command(rules, role, command, CTX, WT), ("allow", ""))
            for hidden in (command.replace("-I", "-I -W ignore"), "PYTHONWARNINGS=ignore " + command):
                with self.subTest(role=role, command=hidden):
                    verdict, reason = policy.decide_command(rules, role, hidden, CTX, WT)
                    self.assertEqual(verdict, "deny")
                    self.assertIn("警告", reason)
                    self.assertNotIn("跑全套", reason)
