import contextlib
import io as streams
import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import _paths  # noqa: F401
import body_lint  # noqa: E402
import lead_io  # noqa: E402
import lead_run  # noqa: E402
from test_lead_run import make  # noqa: E402

LINK = "https://github.com/o/r/issues/7"
REASONS = {"valid": "既有內文早於新格式", "guess": "既有內文可能較舊", "filler": "既有內文較舊，謝謝"}


class GeneratedNotices(unittest.TestCase):
    def setUp(self):
        self.sent = []
        self.io = lead_io.LeadIO("o/r", "lead-acct", run=self.gh)
        self.io.pr_snapshot = lambda pr: {}

    def gh(self, cmd, env=None, stdin=None, **kwargs):
        if cmd[1:3] == ["auth", "token"]:
            return 0, "dummy"
        if cmd[1:3] == ["api", "user"]:
            return 0, "lead-acct"
        if cmd[1:3] == ["issue", "view"]:
            return 0, '{"comments": [], "labels": [], "body": "", "title": "", "state": "OPEN"}'
        if cmd[1:4] == ["issue", "comment", "7"]:
            self.sent.append(stdin)
            return 0, LINK + "#issuecomment-1"
        return 0, "[]"

    def assert_recorded(self, action, marker):
        self.sent.clear()
        with contextlib.redirect_stdout(streams.StringIO()), contextlib.redirect_stderr(streams.StringIO()):
            try:
                result = action()
            except ValueError as error:
                self.fail(f"紀錄留言沒有送出，流程中斷：{error}")
        records = [body for body in self.sent if marker in body]
        self.assertEqual(len(records), 1, self.sent)
        self.assertEqual(body_lint.check_comment(records[0], "decision"), [])
        self.assertIn(LINK, records[0])
        return result

    def test_skip_record_is_posted_whatever_the_reason(self):
        for name, reason in REASONS.items():
            with self.subTest(case=name):
                self.assertIsNone(self.assert_recorded(
                    lambda: lead_run.apply_skip_issue_lint(self.io, 7, reason), lead_io.skip_lint_marker(reason)))

    def test_same_vendor_record_is_posted_whatever_the_reason(self):
        for name, reason in REASONS.items():
            resolved = {"same_vendor_override": reason, "vendor_warnings": ["final_review 與 coding 同廠牌"]}
            with self.subTest(case=name):
                self.assertIsNone(self.assert_recorded(
                    lambda: lead_run.apply_same_vendor_warning(self.io, 7, resolved),
                    lead_io.same_vendor_marker(reason)))

    def test_abandon_is_recorded_and_completed_whatever_the_reason(self):
        for name, reason in REASONS.items():
            with self.subTest(case=name):
                runner, _, _ = make(_paths.tmpdir(), io=self.io)
                runner.bind(self.io)
                args = SimpleNamespace(issue=7, abandon=reason)
                self.assertEqual(self.assert_recorded(
                    lambda: lead_run.run_abandon(runner, self.io, args, runner.box), lead_io.abandon_marker(reason)), 0)


if __name__ == "__main__":
    unittest.main()
