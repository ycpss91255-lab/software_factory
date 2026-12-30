import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402


class ForeignRepoTest(unittest.TestCase):
    def test_same_number_in_other_repo_does_not_count(self):
        for body, expected in (("Closes other/repo#7", "fail"), ("Closes #7", "pass")):
            with self.subTest(body=body):
                pr = {"body": body, "repo": "o/r", "headRefName": "fix/7-demo", "baseRefName": "agent",
                      "closingIssuesReferences": [{"number": 7}], "commits": []}
                self.assertEqual(pr_gates.gate_closes(pr)["status"], expected)
