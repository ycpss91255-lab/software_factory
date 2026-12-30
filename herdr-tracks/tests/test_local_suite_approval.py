import unittest

import _paths
import approvals
import policy
from test_approvals import CTX, CWD
from test_policy_test_commands import FULL


class LocalSuiteApprovalTest(unittest.TestCase):
    def test_only_related_file_allowed_for_builder_and_writer(self):
        pol = policy.load()
        discover = "python3 -I -m unittest discover -s herdr-tracks/tests"
        commands = [
            "python3 -I test-all", "./test-all", "bash test-all",
            "bash -c 'python3 -I test-all'", f"bash -c '{discover}'",
            "PYTHONDONTWRITEBYTECODE=1 python3 -I test-all",
            f"{discover} -p 'test*.py'", f"{discover} -p '*.py'",
            f"{discover} --pattern='*'", *FULL,
        ]
        for role in ("builder", "test_writer"):
            single = dict(type="command", command=f"{discover} -p test_a.py -q")
            self.assertEqual(approvals.decide(pol, role, single, CTX, CWD)[0], "approve", role)
            for command in commands:
                with self.subTest(role=role, command=command):
                    prompt = dict(type="command", command=command)
                    verdict, why = approvals.decide(pol, role, prompt, CTX, CWD)
                    self.assertEqual(verdict, "reject")
                    self.assertRegex(why, r"單一測試檔|逐檔|單檔|-p\s+")
                    self.assertIn("相關", why)
