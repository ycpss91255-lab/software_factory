"""PR 快照的 commit 訊息（#226）：gh pr view 的 messageHeadline 會被截在 72 字元（後面加省略號），
快照要改用 REST 的完整 commit.message 切出主旨與本文，否則長主旨的 issue 引用會掉光，commit_messages 閘門誤判。"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import lead_run  # noqa: E402

FULL = "test(x): red — " + "很長的行為說明" * 8 + "（#7）"
BODY = "指令：\n  t\n\n失敗輸出摘要：\n  FAIL\n"


class G:
    def __init__(self, message=None, files=None):
        self.message = FULL + "\n\n" + BODY if message is None else message

    def gh(self, *a):
        if a[:2] == ("pr", "view"):
            return json.dumps({"title": "T", "body": "B", "comments": [], "files": [],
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

    def test_falls_back_to_pr_view_fields_when_rest_has_no_message(self):
        class NoMsg(G):
            def gh(self, *a):
                if a[:2] == ("pr", "view"):
                    return super().gh(*a)
                return json.dumps({"files": []})
        c = lead_run.fetch_snapshot(NoMsg(), "o/r", 12)["commits"][0]
        self.assertTrue(c["subject"].endswith("…"))


if __name__ == "__main__":
    unittest.main()
