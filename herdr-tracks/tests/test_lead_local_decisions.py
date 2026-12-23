import unittest

import _paths  # noqa: F401
import lead
import lead_run
from test_cap_decision import BUILDER
from test_lead_run import finding, make, ok
from test_lead_run_sync_limit import BehindIO, CONFLICT
from test_red_by_tester_chain import CHAIN, chain_drive, names, val
from test_stale_verdict import SPEC_FAIL


class LocalDecisionTest(unittest.TestCase):
    def setUp(self):
        self.io = BehindIO()
        self.io.conflicts = 0
        self.drive = chain_drive()
        self.heads = iter("bcdef0123456789")

    def dispatch(self, argv):
        response = self.drive(argv)
        if val(argv, "--name") == BUILDER:
            self.io.head = next(self.heads) * 40
        return response

    def run_issue(self, *reasons):
        first, *rest = SPEC_FAIL["checks"]
        reviews = [ok(finding("spec", checks=[dict(first, reason=r), *rest])) for r in reasons]
        self.drive.on("review-spec", *reviews, ok(finding("spec")))
        runner, _, _ = make(_paths.tmpdir(), drive=self.dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def assert_completed(self, result):
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        self.assertNotIn("session_message", result)
        self.assertNotIn("needs-coordinator", self.io.held)

    def test_sync_at_limit_rechecks_updated_head_without_escalation(self):
        self.io.conflicts = 2
        result = self.run_issue()
        self.assert_completed(result)
        self.assertEqual(sum(CONFLICT in t for t in self.drive.tasks[BUILDER]), 2)
        for role in ("review-spec", "review-standards", "tester"):
            self.assertTrue(any(role in n and self.io.head[:12] in self.drive.tasks[n][-1]
                                for n in names(self.drive)), role)

    def test_new_premise_problem_returns_to_test_writer_before_builder(self):
        from test_lead_run import GOOD_BUILD

        reasons = ["測試前提缺少暫存目錄", "測試前提未建立空白輸入檔，保留原斷言"]
        replies = [ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[r])) for r in reasons]
        self.drive = chain_drive([*replies, ok(GOOD_BUILD)])
        result = self.run_issue()
        order = names(self.drive)
        self.assertEqual(order.count(BUILDER), 3, result)
        _, second, third = [i for i, name in enumerate(order) if name == BUILDER]
        writers = order[second + 1:third]
        self.assertTrue(any("test-writer" in n and reasons[1] in self.drive.tasks[n][0] for n in writers))
        self.assert_completed(result)

    def test_distinct_regressions_receive_separate_documented_fixes(self):
        reasons = ("缺少空值檢查", "錯誤訊息漏掉欄位名稱", "輸出順序錯誤")
        result = self.run_issue(*reasons)
        self.assert_completed(result)
        for reason in reasons[1:]:
            self.assertTrue(any(reason in task for task in self.drive.tasks[BUILDER]))
            self.assertTrue(any(reason in body and "依據" in body and "類別" in body
                                for body in self.io.issue_comments(7)), self.io.records)

    def test_repeated_regression_escalates_only_after_one_local_fix(self):
        reason = "錯誤訊息漏掉欄位名稱"
        result = self.run_issue("缺少空值檢查", reason, reason)
        self.assertEqual(lead_run.exit_code(result["status"]), 2)
        self.assertIn("needs-coordinator", self.io.held)
        self.assertEqual(sum(reason in task for task in self.drive.tasks[BUILDER]), 1)
        self.assertIn(reason, self.io.issue_comments(7)[-1])

    def test_unconfirmed_label_suppresses_notification_even_with_comment_url(self):
        class LabelIO(BehindIO):
            def comment(self, issue, body):
                super().comment(issue, body)
                return "https://github.com/o/r/issues/7#issuecomment-123"

            def add_label(self, issue, label):
                self.attempt = (label, len(self.records))
                if self.reject:
                    raise RuntimeError("標籤寫入失敗")

        for reject in (True, False):
            with self.subTest(reject=reject):
                self.io = LabelIO()
                self.io.reject = reject
                self.io.comment(7, "決定：略過驗收並繼續\n類型：approve\n[decision:lead-0123456789]")
                result = self.run_issue("缺少空值檢查", "需要變更 Test seams 並修改驗收標準")
                self.assertIn(lead_run.exit_code(result["status"]), (2, 3))
                self.assertGreater(self.io.attempt[1], 1)
                self.assertIn(self.io.attempt[0], ("needs-decision", "needs-coordinator"))
                self.assertNotIn("session_message", result)
                self.assertFalse(any("需要變更 Test seams" in t for t in self.drive.tasks[BUILDER]))

    def test_busy_pane_retries_same_reviewer_before_escalation(self):
        self.drive.on("review-standards", (1, {"status": "error", "error": "agent_pane_busy pane=p5"}),
                      ok(finding("standards")))
        result = self.run_issue()
        self.assert_completed(result)
        calls = [a for a in self.drive.calls if "review-standards" in val(a, "--name")]
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])

    def test_format_only_failure_at_limit_returns_to_original_reviewer(self):
        from test_gate_fail_count import cmt
        from test_review_handoff_gate import BAD, GOOD

        class FormatIO(BehindIO):
            conflicts = 0

            def pr_snapshot(self, pr):
                snap = super().pr_snapshot(pr)
                if self.head != "c" * 40:
                    return snap
                block = dict(GOOD, task_hash="spec-r1") if self.corrected else BAD
                return dict(snap, comments=[cmt(dict(block, head_sha=self.head), "rev", "spec-r1")])

        self.io = FormatIO()
        self.io.corrected = False
        dispatch = self.dispatch

        def submit(argv):
            response = dispatch(argv)
            if self.io.head == "c" * 40 and "review-spec" in val(argv, "--name"):
                self.io.corrected = True
            return response

        self.dispatch = submit
        result = self.run_issue("缺少空值檢查")
        original = next(n for n in names(self.drive) if "review-spec" in n)
        self.assertTrue(any("handoff_schema" in task and "spec-r1" in task
                            for task in self.drive.tasks[original][1:]), result)
        self.assert_completed(result)
        self.assertTrue(self.io.corrected)
        self.assertEqual(len(self.drive.tasks[BUILDER]), 2)

    def test_unknown_cleanup_state_is_rechecked_without_remerging(self):
        import lead_io

        class CleanupIO(BehindIO):
            conflicts = 0
            merges = 0
            attempts = 0

            def merge(self, issue, binding):
                self.merges += 1
                return super().merge(issue, binding)

            def cleanup(self, issue):
                self.attempts += 1
                if self.attempts == 1:
                    raise lead_io.GhError("清理有失敗項目（結束碼 1）：PR 狀態為 UNKNOWN，尚未合併，不清理")
                return super().cleanup(issue)

        self.io = CleanupIO()
        result = self.run_issue()
        self.assertEqual(self.io.merges, 1)
        self.assertGreaterEqual(self.io.attempts, 2, result)
        self.assert_completed(result)

    def test_stale_merge_retries_with_same_writer_on_new_conflict(self):
        from test_lead_run import GOOD_BUILD
        from test_red_by_tester_chain import WROTE

        conflict = ok(dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"]))
        stale = ok(dict(GOOD_BUILD, status="blocked_real",
                        blockers=["進行中的 merge 不是 origin/agent 的目前版本"]))
        self.drive = chain_drive([conflict, stale, conflict, ok(GOOD_BUILD)])
        self.drive.on("test-writer", ok(WROTE), ok(WROTE), ok(dict(WROTE, red_commits=[])))
        result = self.run_issue()
        order = names(self.drive)
        builders = [i for i, n in enumerate(order) if n == BUILDER]
        self.assertEqual(len(builders), 4, result)
        for i in (0, 2):
            self.assertIn("test-writer", order[builders[i] + 1])
            self.assertEqual(val(self.drive.calls[builders[i] + 1], "--gh-user"), "tw-acct")
        self.assert_completed(result)
