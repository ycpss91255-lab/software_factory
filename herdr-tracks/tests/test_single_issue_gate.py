import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import pr_gates  # noqa: E402


class GateTest(unittest.TestCase):
    def test_reports_offending_commit_and_line(self):
        sha = "f3a37d58" * 5
        line = "AssertionError: 'Closes #7' != '未關閉'"
        pr = {"body": "Closes #1166", "closingIssuesReferences": [{"number": 1166}],
              "commits": [{"sha": "a" * 40, "subject": "提到 #7", "body": ""},
                          {"sha": sha, "subject": "紅燈證據", "body": f"失敗輸出摘要：\n{line}\n結束"}]}
        result = pr_gates.gate_closes(pr)
        self.assertEqual(result["status"], "fail")
        self.assertIn(sha[:7], result["detail"])
        self.assertIn(line, result["detail"])

    def test_closure_union(self):
        for refs, message, expected in (([7], "Fixes #7", "pass"), ([7], "Fixes #8", "fail"),
                                        ([7, 8], "", "fail")):
            with self.subTest(refs=refs, message=message):
                pr = {"body": "Closes #7", "closingIssuesReferences": [{"number": i} for i in refs],
                      "commits": [{"subject": "demo", "body": message}]}
                self.assertEqual(pr_gates.gate_closes(pr)["status"], expected)
