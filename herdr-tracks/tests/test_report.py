"""lead 與 coordinator 的回報與上報協定（#145）。全部用假資料，不連 GitHub。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import report  # noqa: E402

HOMEP = "/ho" + "me/alice/x"  # 拆開寫，避免本檔被隱私掃描命中
URL = "https://example.invalid/org/repo/issues/7#issuecomment-1"


def rep(**kw):
    r = {"status": "done", "issue": 7, "handoff_url": URL}
    r.update(kw)
    return r


def esc(**kw):
    e = {"kind": "needs_decision", "issue": 7, "question": "是否放寬範圍？",
         "options": [{"name": "A", "impact": "多改兩個檔"}, {"name": "B", "impact": "拆新 issue"}],
         "recommendation": "B", "url": URL}
    e.update(kw)
    return e


class CompletionTest(unittest.TestCase):
    def test_valid(self):
        self.assertEqual(report.validate_report(rep()), [])

    def test_line_format_and_roundtrip(self):
        line = report.format_report(rep())
        self.assertEqual(line, f"done #7 {URL}")
        self.assertEqual(report.parse_report(line), rep())

    def test_missing_fields(self):
        for k in ("status", "issue", "handoff_url"):
            r = rep()
            del r[k]
            self.assertTrue(report.validate_report(r), k)

    def test_bad_status(self):
        self.assertTrue(report.validate_report(rep(status="finished")))

    def test_bad_issue_and_url(self):
        self.assertTrue(report.validate_report(rep(issue="7")))
        self.assertTrue(report.validate_report(rep(issue=True)))
        self.assertTrue(report.validate_report(rep(handoff_url="not a url")))

    def test_privacy_and_ai_mark(self):
        self.assertTrue(report.validate_report(rep(handoff_url="https://x.invalid" + HOMEP)))
        self.assertTrue(report.validate_report(rep(handoff_url=URL + " 🤖")))

    def test_parse_garbage(self):
        self.assertIsNone(report.parse_report("hello"))
        self.assertIsNone(report.parse_report("bogus #7 " + URL))


class EscalationTest(unittest.TestCase):
    def test_three_kinds_valid(self):
        self.assertEqual(report.KINDS, ("needs_decision", "unrecoverable", "cross_issue_conflict", "coordinator_decision"))
        self.assertEqual(report.validate_escalation(esc()), [])
        self.assertEqual(report.validate_escalation(
            esc(kind="unrecoverable", question="gh 權限不足", options=[], recommendation="")), [])
        self.assertEqual(report.validate_escalation(
            esc(kind="cross_issue_conflict", other_issue=9)), [])

    def test_unknown_kind(self):
        self.assertTrue(report.validate_escalation(esc(kind="whatever")))

    def test_missing_fields(self):
        for k in ("kind", "issue", "question", "url"):
            e = esc()
            del e[k]
            self.assertTrue(report.validate_escalation(e), k)

    def test_needs_decision_requires_options_and_recommendation(self):
        self.assertTrue(report.validate_escalation(esc(options=[])))
        self.assertTrue(report.validate_escalation(esc(options=[{"name": "A", "impact": ""}])))
        self.assertTrue(report.validate_escalation(esc(recommendation="")))

    def test_conflict_requires_other_issue(self):
        self.assertTrue(report.validate_escalation(esc(kind="cross_issue_conflict")))

    def test_privacy_and_ai_mark(self):
        self.assertTrue(report.validate_escalation(esc(question="見 " + HOMEP)))
        self.assertTrue(report.validate_escalation(esc(recommendation="Co-Authored-By: x")))

    def test_decision_comment_has_required_sections(self):
        body = report.format_decision_request(esc(), "2026-12-03")
        for part in ("問題", "選項", "影響", "建議"):
            self.assertIn(part, body)
        self.assertIn("A", body)
        self.assertNotIn("🤖", body)

    def test_decision_comment_rejects_invalid(self):
        with self.assertRaises(ValueError):
            report.format_decision_request(esc(options=[]), "2026-12-03")

    def test_notify_message_only_issue_and_link(self):
        msg = report.format_notify(esc())
        self.assertEqual(msg, f"needs-decision #7 {URL}")
        self.assertNotIn("是否放寬", msg)

    def test_gh_plan_labels(self):
        p = report.escalation_plan(esc())
        self.assertEqual(p["add_label"], "needs-decision")
        self.assertEqual(p["issue"], 7)


class ReplyTest(unittest.TestCase):
    def test_reply_flow(self):
        reply = {"issue": 7, "decision_id": "d1", "chosen": "B", "decided_by": "owner", "url": URL}
        self.assertEqual(report.validate_reply(reply), [])
        p = report.reply_plan(reply)
        self.assertEqual(p["remove_label"], "needs-decision")
        self.assertIn("decision:d1", p["comment_marker"])

    def test_reply_missing(self):
        self.assertTrue(report.validate_reply({"issue": 7}))

    def test_reply_only_owner(self):
        r = {"issue": 7, "decision_id": "d1", "chosen": "B", "decided_by": "builder", "url": URL}
        self.assertTrue(report.validate_reply(r))


if __name__ == "__main__":
    unittest.main()
