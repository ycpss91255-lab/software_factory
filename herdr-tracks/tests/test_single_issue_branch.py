import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402


class BranchTest(unittest.TestCase):
    def test_foreign_merge(self):
        for branch, expected in (("fix/8-other", "fail"), ("main", "pass"), ("fix/7-part", "pass")):
            with self.subTest(branch=branch):
                merge = {"subject": f"Merge branch '{branch}' into fix/7-demo", "body": "",
                         "parents": ["a" * 40, "b" * 40]}
                pr = {"body": "Closes #7", "headRefName": "fix/7-demo", "baseRefName": "agent",
                      "commits": [merge]}
                self.assertEqual(pr_gates.gate_closes(pr)["status"], expected)

    def test_foreign_merge_targeting_main(self):
        for head, expected in (("agent", "pass"), ("fix/7-demo", "fail")):
            with self.subTest(head=head):
                merge = {"subject": f"Merge branch 'fix/8-other' into {head}", "body": "",
                         "parents": ["a" * 40, "b" * 40]}
                pr = {"body": "Closes #7", "headRefName": head, "baseRefName": "main",
                      "commits": [merge]}
                self.assertEqual(pr_gates.gate_closes(pr)["status"], expected)
