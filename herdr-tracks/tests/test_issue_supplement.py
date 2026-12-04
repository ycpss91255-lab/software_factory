"""issue 內文缺漏以追加留言補充（#312）：內文建立後不編輯，lead 的 Test seams 與格式閘門接受信任作者（lead、admin）
留言中的同名段落；builder、reviewer 等其他作者的留言不算。只經 body_lint.with_supplements 與 Runner.verify／build_task 測試。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "gates"))
import _paths  # noqa: F401,E402
import body_lint  # noqa: E402
import seams  # noqa: E402
from test_lead_run import FakeDrive, FakeIO, GOOD_BUILD, finding, make, ok  # noqa: E402

NO_SEAMS = ("## 任務目標\n做 demo\n\n## 內容\n新增 demo\n\n## Test seams\n\n"
            "## 驗收標準\n- [ ] demo 可用\n\n## 相關\n- 上層：#1\n")
NO_RELATED = ("## 任務目標\n做 demo\n\n## 內容\n新增 demo\n\n## Test seams\n- 介面X｜抓得到：A｜抓不到：B\n\n"
              "## 驗收標準\n- [ ] demo 可用\n")
SEAM_COMMENT = "補充 Test seams（內文不編輯）：\n\n## Test seams\n- 留言介面｜抓得到：C｜抓不到：D\n"
RELATED_COMMENT = "補充缺漏段落：\n\n## 相關\n- 上層：#1\n"


class CommentIO(FakeIO):
    def __init__(self, body, records):
        super().__init__(body=body)
        self.records = list(records)

    def issue_comment_records(self, issue):
        return [dict(r) for r in self.records]


def happy_drive():
    d = FakeDrive()
    d.on("builder", ok(GOOD_BUILD))
    d.on("review-spec", ok(finding("spec")))
    d.on("review-standards", ok(finding("standards")))
    d.on("tester", ok(finding("tester")))
    return d


class WithSupplementsTest(unittest.TestCase):
    def test_comment_section_fills_empty_or_missing_section(self):
        text = body_lint.with_supplements(NO_SEAMS, [SEAM_COMMENT])
        sm, errs = seams.parse_seams(text)
        self.assertEqual(errs, [])
        self.assertEqual(sm[0]["interface"], "留言介面")
        self.assertEqual(body_lint.check_issue(body_lint.with_supplements(NO_RELATED, [RELATED_COMMENT])), [])

    def test_later_comment_wins_and_other_headings_are_ignored(self):
        later = "## Test seams\n- 新介面｜抓得到：E｜抓不到：F\n\n## 其他標題\n不是 issue 段落\n"
        text = body_lint.with_supplements(NO_SEAMS, [SEAM_COMMENT, later])
        self.assertEqual([s["interface"] for s in seams.parse_seams(text)[0]], ["新介面"])
        self.assertNotIn("其他標題", text)

    def test_no_comments_keeps_body(self):
        self.assertEqual(body_lint.with_supplements(NO_SEAMS, []), NO_SEAMS)


class VerifyAcceptsCommentTest(unittest.TestCase):
    def run_verify(self, body, records):
        with tempfile.TemporaryDirectory() as tmp:
            r, d, _ = make(tmp, drive=happy_drive(), io=CommentIO(body, records))
            res = r.verify(7)
            task = r.build_task()
        return res, d, task

    def test_admin_seam_comment_passes_gate_and_reaches_builder_task(self):
        res, d, task = self.run_verify(NO_SEAMS, [{"author": "adm", "body": SEAM_COMMENT}])
        self.assertNotIn("decision", res)
        self.assertTrue(d.calls)
        self.assertIn("留言介面", task)

    def test_lead_comment_supplies_missing_section(self):
        res, _, _ = self.run_verify(NO_RELATED, [{"author": "lead-acct", "body": RELATED_COMMENT}])
        self.assertNotIn("decision", res)

    def test_bypass_untrusted_author_comment_is_ignored(self):
        for who in ("bld", "rev", "tst", "someone"):
            res, d, _ = self.run_verify(NO_SEAMS, [{"author": who, "body": SEAM_COMMENT}])
            self.assertEqual(res["decision"]["kind"], "seam_change", who)
            self.assertEqual(d.calls, [], who)
            res, _, _ = self.run_verify(NO_RELATED, [{"author": who, "body": RELATED_COMMENT}])
            self.assertEqual(res["decision"]["kind"], "scope_change", who)


if __name__ == "__main__":
    unittest.main()
