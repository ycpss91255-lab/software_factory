import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402


class GateTest(unittest.TestCase):
    def test_closure_union(self):
        for refs, message, expected in (([7], "Fixes #7", "pass"), ([7], "Fixes #8", "fail"),
                                        ([7, 8], "", "fail")):
            with self.subTest(refs=refs, message=message):
                pr = {"body": "Closes #7", "closingIssuesReferences": [{"number": i} for i in refs],
                      "commits": [{"subject": "demo", "body": message}]}
                self.assertEqual(pr_gates.gate_closes(pr)["status"], expected)
