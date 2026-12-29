import json
from _snapshot_gh import snapshot_reply
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401
import lead_run  # noqa: E402

FULL = "test(x): red — " + "很長的行為說明" * 8 + "（#7）"
BODY = "指令：\n  t\n\n失敗輸出摘要：\n  FAIL\n"


class G:
    def __init__(self, message=None, files=None):
        self.message = FULL + "\n\n" + BODY if message is None else message

    def gh(self, *a):
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {"title": "T", "body": "B", "comments": [], "files": [],
                               "commits": [{"oid": "abc", "messageHeadline": FULL[:70] + "…", "messageBody": "…" + BODY}]})
        return json.dumps({"commit": {"message": self.message}, "files": [{"filename": "a.py", "additions": 1, "deletions": 0}]})


class SnapshotMessageTest(unittest.TestCase):
    def test_subject_and_body_come_from_the_full_commit_message(self):
        c = lead_run.fetch_snapshot(G(), "o/r", 12)["commits"][0]
        self.assertEqual(c["subject"], FULL)
        self.assertTrue(c["subject"].endswith("（#7）"))
        self.assertEqual(c["body"].strip(), BODY.strip())

    def test_message_without_body_gives_empty_body(self):
        c = lead_run.fetch_snapshot(G(message="docs(x): 說明（#7）"), "o/r", 12)["commits"][0]
        self.assertEqual((c["subject"], c["body"]), ("docs(x): 說明（#7）", ""))

    def test_missing_rest_message_fails_instead_of_using_the_truncated_headline(self):
        class NoMsg(G):
            def gh(self, *a):
                if a[:2] in (("pr", "view"), ("api", "graphql")):
                    return super().gh(*a)
                return json.dumps({"files": []})
        with self.assertRaisesRegex(RuntimeError, "abc"):
            lead_run.fetch_snapshot(NoMsg(), "o/r", 12)

    def test_empty_rest_message_also_fails(self):
        with self.assertRaisesRegex(RuntimeError, "abc"):
            lead_run.fetch_snapshot(G(message=""), "o/r", 12)

    def test_truncated_headline_never_reaches_the_snapshot(self):
        snap = lead_run.fetch_snapshot(G(), "o/r", 12)
        for c in snap["commits"]:
            self.assertNotIn("…", c["subject"])
            self.assertNotIn("…", c["body"][:1])


class LongSubjectGateTest(unittest.TestCase):
    def gate(self, subject):
        sys.path.insert(0, os.path.join(HERE, "..", "gates"))
        import pr_gates
        snap = lead_run.fetch_snapshot(G(message=subject + "\n\n" + BODY), "o/r", 12)
        return next(r for r in pr_gates.evaluate(snap) if r["name"] == "commit_messages")

    def test_long_cjk_subject_with_fullwidth_parens_passes(self):
        subject = "docs(gates): 既有 issue 豁免、--skip-issue-lint、research 類 Test seams 免填的設定與用法說明（#228）"
        self.assertGreater(len(subject), 72)
        self.assertEqual(self.gate(subject)["status"], "pass")

    def test_long_subject_without_issue_ref_still_fails(self):
        subject = "docs(gates): " + "很長的說明" * 20
        self.assertGreater(len(subject), 72)
        self.assertEqual(self.gate(subject)["status"], "fail")


if __name__ == "__main__":
    unittest.main()
