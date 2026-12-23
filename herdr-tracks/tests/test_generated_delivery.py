import contextlib
import io as streams
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import _paths  # noqa: F401
import body_lint  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
from test_generated_escalations import QUESTION  # noqa: E402
from test_lead import OK, FakeIO  # noqa: E402

ESCALATIONS = {
    "plain": {"blocker": "權限不足"},
    "guess_blocker": {"blocker": "CI 失敗，可能是網路中斷"},
    "guess_question": {**OK, "decision": {**QUESTION, "question": "測試可能不足，要放寬嗎？"}},
    "guess_option": {**OK, "decision": {**QUESTION, "options": [{"name": "維持", "impact": "可能延後"}]}},
    "filler": {"blocker": "權限不足，請隨時補上"},
    "heading": {"blocker": "權限不足\n## 阻擋\n說明"},
}


class GeneratedDelivery(unittest.TestCase):
    def test_closing_keeps_valid_known_issues(self):
        io = FakeIO([])
        entries = ["test_a 逾時", "可能是網路中斷", "test_b 回傳 1"]
        with contextlib.redirect_stderr(streams.StringIO()) as log:
            result = lead.close_team(7, io, "merged", 12, "ab" * 20, False, pre_existing=entries)
        self.assert_delivered(io, result)
        body = io.comments[0]
        self.assertIn(entries[0], body)
        self.assertIn(entries[2], body)
        self.assertNotIn(entries[1], body)
        self.assertIn(entries[1], log.getvalue())
        between = body.split(entries[0], 1)[1].split(entries[2], 1)[0]
        self.assertIn(io.issue_url(7), between)

    def test_closing_replaces_only_invalid_decisions(self):
        io = FakeIO([])
        entries = ["保留驗收項目", "可能需要延期", "維持審查順序", "謝謝協助"]
        with contextlib.redirect_stderr(streams.StringIO()) as log:
            result = lead.close_team(7, io, "merged", 12, "ab" * 20, False, decisions=entries)
        self.assert_delivered(io, result)
        sent = handoff.parse(io.comments[0])["decisions"]
        self.assertEqual(len(sent), len(entries))
        for index, entry in enumerate(entries):
            self.assertIn(entry, log.getvalue())
            if index in (1, 3):
                self.assertNotIn(entry, io.comments[0])
                self.assertIn(io.issue_url(7), sent[index])
            else:
                self.assertIn(entry, sent[index])

    def assert_delivered(self, io, result):
        self.assertEqual(len(io.comments), 1, f"交接留言沒有送出：{result}")
        self.assertEqual(body_lint.check_comment(io.comments[0], "handoff"), [])

    def test_minimal_closing_handoff_when_text_outside_the_items_is_invalid(self):
        io = FakeIO([])
        io.usage_section = lambda issue: "用量可能不完整"
        with contextlib.redirect_stderr(streams.StringIO()) as log:
            result = lead.close_team(7, io, "merged", 12, "ab" * 20, False, decisions=["可能需要延期"])
        self.assert_delivered(io, result)
        self.assertIn(io.issue_url(7), io.comments[0].partition("```json")[0])
        for text in ("用量可能不完整", "可能需要延期"):
            self.assertNotIn(text, io.comments[0])
            self.assertIn(text, log.getvalue())

    def test_escalation_keeps_valid_blocker_when_an_option_is_invalid(self):
        io = FakeIO([ESCALATIONS["guess_option"]])
        with contextlib.redirect_stderr(streams.StringIO()) as log:
            self.assert_delivered(io, lead.run_issue(7, io))
        blockers = handoff.parse(io.comments[0])["blockers"]
        self.assertEqual(len(blockers), 1)
        self.assertIn("要放寬範圍嗎？", blockers[0])
        self.assertNotIn("可能延後", io.comments[0])
        self.assertIn("可能延後", log.getvalue())

    def test_escalation_handoff_is_posted_whatever_the_reported_text(self):
        for name, reported in ESCALATIONS.items():
            with self.subTest(case=name):
                io = FakeIO([reported])
                self.assert_delivered(io, lead.run_issue(7, io))

    def test_closing_handoff_is_posted_whatever_the_reason_or_known_issues(self):
        for name, outcome, pr, sha, extra in (
                ("plain", "abandoned", None, None, {"reason": "需求取消"}),
                ("guess_reason", "abandoned", None, None, {"reason": "需求可能重複"}),
                ("filler_reason", "abandoned", None, None, {"reason": "需求取消，謝謝"}),
                ("known_issue", "merged", 12, "ab" * 20, {"pre_existing": ["test_x 逾時，可能是網路中斷"]})):
            with self.subTest(case=name):
                io = FakeIO([])
                self.assert_delivered(io, lead.close_team(7, io, outcome, pr, sha, False, **extra))


if __name__ == "__main__":
    unittest.main()
