import unittest

import _paths
import decisions
import lead
import lead_run
from test_cap_decision import BUILDER, CapIO
from test_lead_needs_decision import FIRST
from test_lead_run import finding, make, ok
from test_red_by_tester_chain import chain_drive, names, val
from test_two_stage_review import FINAL_PASS, TWO


class FinalOnlyRedoTest(unittest.TestCase):
    def resume(self, reason, changed=False, defect=False):
        tmp = _paths.tmpdir()
        io = CapIO()
        first = chain_drive()
        first.on("review-spec", ok(FIRST), ok(finding("spec")))
        fixes = [dict(issue=reason, needs_decision="permission")]
        if defect:
            fixes.append(dict(issue="缺少空值檢查", needs_decision="none"))
        final = dict(verdict="fixes", summary=reason, fixes=fixes)
        if reason == "分頁沒有空位":
            first.on("review-final", (1, {"status": "error", "error": reason}))
        else:
            first.on("review-final", ok(final))

        def dispatch(argv):
            if val(argv, "--name") == BUILDER and BUILDER in first.tasks:
                io.head = "b" * 40
            return first(argv)

        initial, _, _ = make(tmp, drive=dispatch, io=io, resolved=TWO, patch_id_fn=lambda: io.head)
        initial.bind(io)
        lead.run_issue(7, io, max_failures=1)
        self.assertIn(reason, io.issue_comments(7)[-1])
        if changed:
            io.head = "e" * 40
        decision = "允許最後審查者執行完整測試，確認通過後再合併。"
        if reason == "分頁沒有空位":
            decision = "已釋出分頁空位，請接續尚未完成的最後審查。"
        io.comment(7, decisions.coordinator_comment("return", "#1091", decision, "2026-12-31"))
        self.assertIsNone(lead_run.apply_decision(io, 7, decision))
        drive = chain_drive()
        drive.on("review-final", ok(FINAL_PASS))
        runner, _, _ = make(tmp, drive=drive, io=io, resolved=TWO,
                            patch_id_fn=lambda: io.head)
        runner.bind(io)
        lead.run_issue(7, io, max_failures=1)
        return names(drive)

    def test_only_final_restarts_for_missing_suite(self):
        for reason in ("決定不允許執行完整測試，完整測試未執行", "本 head 沒有完整測試結果"):
            with self.subTest(reason=reason):
                roles = self.resume(reason)
                self.assertEqual(len(roles), 1, roles)
                self.assertIn("review-final", roles[0])

    def test_changed_head_or_content_fix_restarts_writing(self):
        for flag in ("changed", "defect"):
            with self.subTest(flag=flag):
                roles = self.resume("完整測試未執行", **{flag: True})
                self.assertIn("test-writer", roles[0])

    def test_resume_unstarted_final_after_slot_available(self):
        roles = self.resume("分頁沒有空位")
        self.assertEqual(len(roles), 1, roles)
        self.assertIn("review-final", roles[0])
