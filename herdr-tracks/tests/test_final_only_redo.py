import unittest

import _paths
import decisions
import full_suite
import lead
import lead_run
from test_base_return import install_suite, suite_row
from test_cap_decision import BUILDER
from test_lead_run import finding, make, ok
from test_lead_run_sync_limit import BehindIO
from test_red_by_tester_chain import chain_drive, names, val
from test_stale_verdict import SPEC_FAIL, CachingDrive
from test_two_stage_review import FINAL_PASS, TWO

NOT_RUN = "決定不允許執行完整測試，完整測試未執行"
NO_RESULT = dict(suite_row(1), state="error", description="test --all (exit 1) tests=0")
NO_SLOT = (4, {"status": "failed", "reason": "unexpected_error", "code": None,
               "error": "TeamLayoutError：i7 tab 寬 184、高 54 行，每欄最多 3 個 16 行的 pane；位置未建立"})


def returned(*fixes):
    return ok(dict(verdict="fixes", summary="尚不能合併", return_reasons=[reason for _, reason in fixes],
                   fixes=[dict(issue=issue, needs_decision="permission") for issue, _ in fixes]))


class FinalOnlyRedoTest(unittest.TestCase):
    def start(self):
        self.tmp = _paths.tmpdir()
        self.io = BehindIO()
        self.io.conflicts = 0
        self.heads = iter("bcdef0123456789")
        self.drive = CachingDrive(chain_drive())
        self.drive.on("review-final", ok(dict(FINAL_PASS, return_reasons=[])))
        self.rows, self.exits, self.during_final = {}, {}, None

    def run_lead(self, limit=1):
        before = len(self.drive.calls)

        def dispatch(argv):
            if "review-final" in val(argv, "--name") and self.during_final is not None:
                self.rows[self.io.head] = self.during_final
            response = self.drive(argv)
            if val(argv, "--name") == BUILDER:
                self.io.head = next(self.heads) * 40
            return response

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=TWO, patch_id_fn=lambda: self.io.head)
        install_suite(runner, self.io, self.exits, self.rows)
        runner.bind(self.io)
        result = lead.run_issue(7, self.io, max_failures=limit)
        return result, names(self.drive)[before:]

    def decide(self, kind, text):
        self.io.comment(7, decisions.coordinator_comment(kind, "#1091", text, "2026-12-31"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, text))

    def stop_at_final(self, *fixes, status):
        self.start()
        self.drive.on("review-spec", ok(SPEC_FAIL), ok(finding("spec")))
        self.drive.on("review-final", returned(*fixes))
        self.during_final = status
        result, roles = self.run_lead()
        self.assertEqual((result["status"], roles[-1]), ("blocked", "i7-claude-review-final-r2"), result)
        self.assertIn(fixes[0][0], self.io.records[-1]["body"])
        self.during_final = None
        self.drive.on("review-final", ok(dict(FINAL_PASS, return_reasons=[])))

    def redo(self, limit=1):
        self.decide("return", "允許最後審查者執行完整測試，確認通過後再合併。")
        return self.run_lead(limit)[1]

    def stop_without_slot(self, role):
        self.start()
        self.drive.on(role, NO_SLOT)
        result, roles = self.run_lead()
        self.assertEqual(result["status"], "blocked", result)
        self.assertIn(role, roles[-1])
        self.drive.on(role, ok(dict(FINAL_PASS, return_reasons=[]) if role == "review-final" else finding(role)))

    def resume_slot(self, kind):
        self.decide(kind, "已釋出分頁空位，請接續尚未完成的審查。")
        return self.run_lead()[1]

    def assert_only(self, roles, *expected):
        self.assertEqual(len(roles), len(expected), roles)
        for name, role in zip(roles, expected):
            self.assertIn(role, name)

    def test_only_final_restarts_for_missing_suite(self):
        for name, status in (("沒有執行", {}), ("沒有結果", NO_RESULT)):
            with self.subTest(name):
                self.stop_at_final((NOT_RUN, "full_suite"), status=status)
                self.assert_only(self.redo(), "review-final")

    def test_changed_head_or_content_fix_restarts_writing(self):
        missing = (NOT_RUN, "full_suite")
        for name, fixes, status, changed in (
                ("head 已改變", [missing], {}, True),
                ("另有內容缺陷", [missing, ("缺少空值檢查", "defect")], {}, False),
                ("缺陷的說明提到完整測試", [(NOT_RUN, "defect")], suite_row(0), False),
                ("完整測試失敗", [("full-suite 失敗 (exit 1)", "full_suite")], suite_row(1), False)):
            with self.subTest(name):
                self.stop_at_final(*fixes, status=status)
                if changed:
                    self.io.head = "9" * 40
                self.assertIn("test-writer", self.redo()[0])

    def test_resume_unstarted_final_after_slot_available(self):
        self.stop_without_slot("review-final")
        self.assert_only(self.resume_slot("return"), "review-final")

    def test_resume_unstarted_role_keeps_finished_reviews(self):
        for kind, role, expected in (("approve", "tester", ("tester", "review-final")),
                                     ("return", "tester", ("tester", "review-final")),
                                     ("approve", "review-final", ("review-final",))):
            with self.subTest(kind=kind, role=role):
                self.stop_without_slot(role)
                self.assert_only(self.resume_slot(kind), *expected)

    def test_changed_head_after_missing_slot_reviews_again(self):
        for role in ("tester", "review-final"):
            with self.subTest(role):
                self.stop_without_slot(role)
                self.io.head = "9" * 40
                self.assertTrue([name for name in self.resume_slot("approve") if "review-spec" in name])

    def test_final_redo_does_not_use_up_the_return_limit(self):
        self.stop_at_final((NOT_RUN, "full_suite"), status={})
        self.drive.on("review-final", returned(("缺少空值檢查", "defect")))
        roles = self.redo(limit=2)
        self.assertIn("review-final", roles[0], roles)
        self.assertIn(BUILDER, roles)

    def test_redo_without_suite_result_starts_no_reviewer(self):
        self.stop_at_final((NOT_RUN, "full_suite"), status={})
        self.exits[self.io.head] = (full_suite.REMOTE_ERROR, NO_RESULT)
        self.assertEqual(self.redo(), [])

    def test_resume_after_remote_error_before_final(self):
        for kind in ("return", "approve"):
            with self.subTest(kind=kind):
                self.start()
                self.exits["b" * 40] = (full_suite.REMOTE_ERROR, NO_RESULT)
                result, roles = self.run_lead()
                self.assertEqual(result["status"], "blocked", result)
                self.assertFalse(any("review-final" in role for role in roles))
                self.exits.clear()
                self.decide(kind, "遠端測試環境已恢復，請接續審查。")
                self.assert_only(self.run_lead()[1], "review-final")

    def test_new_decision_after_remote_error_in_final_redo(self):
        for kind in ("return", "approve"):
            with self.subTest(kind=kind):
                self.stop_at_final((NOT_RUN, "full_suite"), status={})
                self.exits[self.io.head] = (full_suite.REMOTE_ERROR, NO_RESULT)
                self.assertEqual(self.redo(), [])
                self.exits.clear()
                self.decide(kind, "遠端測試環境已恢復，請接續最後審查。")
                self.assert_only(self.run_lead()[1], "review-final")

    def test_changed_head_after_remote_error_reviews_again(self):
        for kind in ("return", "approve"):
            with self.subTest(kind=kind):
                self.start()
                self.exits["b" * 40] = (full_suite.REMOTE_ERROR, NO_RESULT)
                self.run_lead()
                self.exits.clear()
                self.io.head = "9" * 40
                self.decide(kind, "遠端測試環境已恢復，請接續審查。")
                self.assertTrue([name for name in self.run_lead()[1] if "review-spec" in name])

    def test_resume_tester_keeps_decision_across_remote_retry(self):
        self.stop_without_slot("tester")

        self.exits[self.io.head] = (full_suite.REMOTE_RETRY, NO_RESULT)
        before = len(self.drive.calls)
        with self.assertRaisesRegex(lead_run.Waiting, "running"):
            self.resume_slot("return")
        self.exits.clear()
        self.run_lead()
        self.assert_only(names(self.drive)[before:], "tester", "review-final")

    def test_restart_after_remote_retry_keeps_approved_reviews(self):
        self.stop_without_slot("tester")
        self.exits[self.io.head] = (full_suite.REMOTE_RETRY, NO_RESULT)
        before = len(self.drive.calls)
        with self.assertRaisesRegex(lead_run.Waiting, "running"):
            self.resume_slot("approve")
        self.exits.clear()
        self.run_lead()
        self.assert_only(names(self.drive)[before:], "tester", "review-final")
