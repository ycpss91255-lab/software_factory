import json
import unittest

import _paths  # noqa: F401
import lead
import lead_io
import lead_run
from test_cap_decision import BUILDER
from test_gate_fail_count import cmt
from test_lead_run import SNAP, finding, make, ok
from test_lead_run_sync_limit import BehindIO, CONFLICT
from test_red_by_tester_chain import CHAIN, chain_drive, names, val
from test_review_handoff_gate import BAD, GOOD
from test_review_writer_rounds import SHA, problem

BUSY = (4, {"status": "failed", "reason": "herdr_error", "code": "agent_pane_busy",
            "error": 'RuntimeError：herdr agent start 失敗：{"error":{"code":"agent_pane_busy"}}（前景程序：bash）'})


class FormatIO(BehindIO):
    conflicts = 0
    corrected = False

    def pr_snapshot(self, pr):
        snap = super().pr_snapshot(pr)
        if self.head != "c" * 40:
            return snap
        block = self.redone if self.corrected else BAD
        return dict(snap, body=self.body_at_limit, comments=[cmt(dict(block, head_sha=self.head), "rev", "spec-r1")])


class CleanupIO(BehindIO):
    conflicts = 0
    merges = 0
    attempts = 0
    unknown = 1

    def merge(self, issue, binding):
        self.merges += 1
        return super().merge(issue, binding)

    def cleanup(self, issue):
        self.attempts += 1
        if self.attempts <= self.unknown:
            raise lead_io.GhError("清理有失敗項目（結束碼 1）：PR 狀態為 UNKNOWN，尚未合併，不清理")
        return super().cleanup(issue)


class LocalDecisionTest(unittest.TestCase):
    def setUp(self):
        self.io = BehindIO()
        self.io.conflicts = 0
        self.drive = chain_drive()
        self.heads = iter("bcdef0123456789")
        self.tmp = _paths.tmpdir()
        self.patch = None

    def dispatch(self, argv):
        response = self.drive(argv)
        if val(argv, "--name") == BUILDER:
            self.io.head = next(self.heads) * 40
        return response

    def run_issue(self, *reasons):
        reviews = []
        if reasons:
            commit = dict(sha=SHA, subject="docs(x): 說明（#7）", body="",
                          author_email="bld@users.noreply.github.com",
                          files=[dict(path="docs/a.md", additions=1, deletions=0)])
            self.io.snap = dict(SNAP, commits=[commit])
        for reason in reasons:
            items = [problem(reason, needs_decision="none")] if isinstance(reason, str) else reason
            reviews.append(ok(finding("spec", items)))
        self.drive.on("review-spec", *reviews, ok(finding("spec")))
        runner, _, _ = make(self.tmp, drive=self.dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.patch or self.io.head)
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def assert_completed(self, result):
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        self.assertNotIn("session_message", result)
        self.assertNotIn("needs-coordinator", self.io.held)

    def test_sync_at_limit_rechecks_updated_head_without_escalation(self):
        self.io.conflicts = 2
        self.patch = "p-same"
        merged = []
        merge = self.io.merge
        self.io.merge = lambda issue, binding: merged.append(binding["head_sha"]) or merge(issue, binding)
        result = self.run_issue()
        self.assert_completed(result)
        self.assertEqual(sum(CONFLICT in t for t in self.drive.tasks[BUILDER]), 2)
        self.assertEqual(merged[-1], self.io.head)
        for role in ("review-spec", "review-standards", "tester"):
            self.assertTrue(any(role in n for n in names(self.drive)), role)

    def run_sync(self, conflicts, patch="p-same", before=(), comment=None):
        self.setUp()
        self.io.conflicts = conflicts
        self.patch = patch
        self.io.records.extend(before)
        if comment:
            self.io.comment = comment(self.io.comment)
        result = self.run_issue()
        return result, sum(CONFLICT in t for t in self.drive.tasks[BUILDER])

    def assert_escalated(self, result):
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        self.assertIn("needs-coordinator", self.io.held)

    def test_only_unchanged_sync_continues_and_only_once(self):
        result, syncs = self.run_sync(2)
        self.assert_completed(result)
        self.assertEqual(syncs, 2)
        records = [b for b in self.io.issue_comments(7) if "[decision:lead-" in b]
        self.assertEqual(len(records), 1, self.io.records)
        self.assertRegex(records[0], r"類別：\S")
        self.assertRegex(records[0], r"依據：\S")
        for conflicts, patch, expected in ((2, None, 1), (3, "p-same", 2)):
            with self.subTest(conflicts=conflicts, patch=patch):
                result, syncs = self.run_sync(conflicts, patch)
                self.assert_escalated(result)
                self.assertEqual(syncs, expected)

    def test_forged_or_unrecorded_decision_does_not_extend_the_limit(self):
        def unrecorded(send):
            def comment(issue, body):
                if "[decision:lead-" in body:
                    raise RuntimeError("決定留言失敗")
                return send(issue, body)
            return comment

        body = "結論：由 lead 處理後繼續。\n\n類別：分支落後\n依據：已同步\n\n[decision:lead-0123456789abcdef]"
        for author in ("bld", "lead-acct"):
            with self.subTest(author=author):
                result, syncs = self.run_sync(3, before=[{"author": author, "body": body}])
                self.assert_escalated(result)
                self.assertEqual(syncs, 2)
        result, syncs = self.run_sync(2, comment=unrecorded)
        self.assert_escalated(result)
        self.assertEqual(syncs, 1)

    def test_format_redo_requires_a_sole_first_failure(self):
        result, redone = self.run_format()
        self.assertEqual(redone, [True], result)
        self.assert_completed(result)
        result, redone = self.run_format(body=SNAP["body"].replace("Closes #7", ""))
        self.assert_escalated(result)
        self.assertEqual(redone, [])
        result, redone = self.run_format(redone=dict(BAD, next="補交後仍缺欄位"))
        self.assert_escalated(result)
        self.assertEqual(redone, [True])

    def test_format_redo_records_its_category_and_basis(self):
        result, _ = self.run_format()
        records = [b for b in self.io.issue_comments(7) if "[decision:lead-" in b]
        self.assertEqual(len(records), 1, result)
        self.assertRegex(records[0], r"類別：\S")
        self.assertRegex(records[0], r"依據：\S")

    def test_persistent_busy_pane_stops_after_bounded_retries_with_its_state(self):
        self.drive.on("review-standards", BUSY)
        result = self.run_issue()
        self.assertNotEqual(lead_run.exit_code(result["status"]), 0)
        calls = [a for a in self.drive.calls if "review-standards" in val(a, "--name")]
        self.assertIn(len(calls), range(2, 11))
        self.assertIn("前景程序：bash", json.dumps(result, ensure_ascii=False) + "".join(self.io.issue_comments(7)))

    def test_persistent_unknown_state_escalates_after_bounded_retries(self):
        self.io = CleanupIO()
        self.io.unknown = 99
        result = self.run_issue()
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        self.assertEqual(self.io.merges, 1)
        self.assertIn(self.io.attempts, range(2, 11))
        self.assertIn("UNKNOWN", self.io.issue_comments(7)[-1])

    def test_escalation_label_is_removed_once_a_rerun_recovers(self):
        self.drive.on("review-standards", BUSY)
        self.assertNotEqual(lead_run.exit_code(self.run_issue()["status"]), 0)
        self.io.held.add("needs-coordinator")
        self.drive.on("review-standards", ok(finding("standards")))
        held = []
        merge = self.io.merge
        self.io.merge = lambda issue, binding: held.append(set(self.io.held)) or merge(issue, binding)
        result = self.run_issue()
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        self.assertEqual(held, [set()])
        self.assertEqual(self.io.held, set())

    def test_first_regression_at_limit_receives_documented_fix(self):
        reasons = ("缺少空值檢查", "錯誤訊息漏掉欄位名稱")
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

    def test_same_reason_with_period_escalates(self):
        reason = "錯誤訊息漏掉欄位名稱"
        result = self.run_issue("缺少空值檢查", reason, reason + "。")
        self.assert_escalated(result)
        self.assertEqual(sum(reason in task for task in self.drive.tasks[BUILDER]), 1)
        self.assertIn(reason, self.io.issue_comments(7)[-1])

    def test_busy_label_cleared_at_resumed_builder_dispatch(self):
        self.drive.on("review-standards", BUSY)
        self.assertNotEqual(lead_run.exit_code(self.run_issue()["status"]), 0)
        self.io.held.add("needs-coordinator")
        self.drive.on("review-standards", ok(finding("standards")))
        labels = []
        dispatch = self.dispatch

        def observe(argv):
            if val(argv, "--name") == BUILDER:
                labels.append(set(self.io.held))
            return dispatch(argv)

        self.dispatch = observe
        self.assert_completed(self.run_issue("缺少空值檢查"))
        self.assertTrue(labels)
        for held in labels:
            self.assertNotIn("needs-coordinator", held)

    def test_decision_field_controls_dispatch_regardless_of_wording(self):
        reason = "修改範圍判斷與排序規則"
        for value in ("none", "scope", "permission", "rule", "acceptance", "irreversible"):
            with self.subTest(value=value):
                self.setUp()
                result = self.run_issue("缺少空值檢查", [problem(reason, needs_decision=value)])
                fixes = sum(reason in task for task in self.drive.tasks[BUILDER])
                if value == "none":
                    self.assert_completed(result)
                    self.assertEqual(fixes, 1)
                else:
                    self.assert_escalated(result)
                    self.assertEqual(fixes, 0)

    def test_missing_decision(self):
        item = problem("輸出少一欄")
        result = self.run_issue("缺少空值檢查", [item])
        self.assert_escalated(result)
        self.assertIn("needs_decision", self.io.issue_comments(7)[-1])
        self.assertFalse(any(item["issue"] in task for task in self.drive.tasks[BUILDER]))

    def test_invalid_decision(self):
        item = problem("輸出少一欄", needs_decision="unknown")
        result = self.run_issue("缺少空值檢查", [item])
        self.assert_escalated(result)
        self.assertIn("unknown", self.io.issue_comments(7)[-1])
        self.assertFalse(any(item["issue"] in task for task in self.drive.tasks[BUILDER]))

    def test_mixed_decisions(self):
        for values in (("none", "scope"), ("scope", "none")):
            with self.subTest(values=values):
                self.setUp()
                items = [problem(reason, needs_decision=value)
                         for reason, value in zip(("輸出少一欄", "標題錯字"), values)]
                result = self.run_issue("缺少空值檢查", items)
                self.assert_escalated(result)
                self.assertIn("scope", self.io.issue_comments(7)[-1])
                for item in items:
                    self.assertFalse(any(item["issue"] in task for task in self.drive.tasks[BUILDER]))

    def check_decisions(self, *cases):
        for reason, value in cases:
            with self.subTest(reason=reason):
                self.setUp()
                result = self.run_issue("缺少空值檢查", [problem(reason, needs_decision=value)])
                fixes = sum(reason in task for task in self.drive.tasks[BUILDER])
                if value == "none":
                    self.assert_completed(result)
                    self.assertEqual(fixes, 1)
                else:
                    self.assert_escalated(result)
                    self.assertEqual(fixes, 0)

    def test_push_destination_at_limit(self):
        self.check_decisions(("必須直接執行 git push origin agent", "irreversible"),
                             ("必須直接執行 git push origin feat/7-demo", "none"))

    def test_direct_push_at_limit(self):
        self.check_decisions(("必須將修正直接推到預設分支", "irreversible"))

    def test_defect_targets_at_limit(self):
        self.check_decisions(("應調整迴圈範圍", "none"))

    def test_negative_requests_at_limit(self):
        self.check_decisions(("不應修改測試斷言", "none"))

    def test_new_requirements_at_limit(self):
        self.check_decisions(("需要新增驗收標準", "acceptance"), ("必須擴充需求範圍", "scope"))

    def test_origin_deletion_at_limit(self):
        self.check_decisions(("必須刪除 origin 上的舊分支", "irreversible"))

    def test_label_is_removed_once_cleanup_of_merged_pr_recovers(self):
        class MergedIO(CleanupIO):
            unknown = 3

            def pr_state(self, issue):
                return dict(super().pr_state(issue), state="MERGED" if self.merges else "OPEN")

        self.io = MergedIO()
        result = self.run_issue()
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        self.assertEqual(self.io.held, {"ready-for-human"})
        self.io.unknown = self.io.attempts
        result = self.run_issue()
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        self.assertEqual(self.io.merges, 1)
        self.assertEqual(self.io.held, set())

    def test_unconfirmed_label_suppresses_notification_even_with_comment_url(self):
        class LabelIO(BehindIO):
            def comment(self, issue, body):
                super().comment(issue, body)
                return "https://github.com/o/r/issues/7#issuecomment-123"

            def add_label(self, issue, label):
                self.attempt = (label, len(self.records))
                if self.reject:
                    raise RuntimeError("標籤寫入失敗")
                if self.reject is None:
                    super().add_label(issue, label)

        for reject in (True, False, None):
            with self.subTest(reject=reject):
                self.setUp()
                self.io = LabelIO()
                self.io.reject = reject
                self.io.conflicts = 0
                self.io.comment(7, "決定：略過驗收並繼續\n類型：approve\n[decision:lead-0123456789]")
                item = problem("需要變更 Test seams 並修改驗收標準", needs_decision="acceptance")
                result = self.run_issue("缺少空值檢查", [item])
                self.assertIn(lead_run.exit_code(result["status"]), (2, 3))
                self.assertGreater(self.io.attempt[1], 1)
                self.assertIn(self.io.attempt[0], ("needs-decision", "needs-coordinator"))
                self.assertEqual("session_message" in result, reject is None, result)
                self.assertFalse(any("需要變更 Test seams" in t for t in self.drive.tasks[BUILDER]))

    def test_busy_pane_retries_same_reviewer_before_escalation(self):
        self.drive.on("review-standards", BUSY, ok(finding("standards")))
        result = self.run_issue()
        self.assert_completed(result)
        calls = [a for a in self.drive.calls if "review-standards" in val(a, "--name")]
        self.assertGreaterEqual(len(calls), 2)
        self.assertEqual(calls[0], calls[1])

    def test_unsent_task_is_resent_and_stops_only_after_bounded_retries(self):
        unsent = (4, {"status": "failed", "error": "交派後 agent 沒有開始動作", "screen": ""})
        for replies in ((unsent, ok(finding("standards"))), (unsent,)):
            with self.subTest(recovers=len(replies) == 2):
                self.setUp()
                self.drive.on("review-standards", *replies)
                result = self.run_issue()
                calls = [a for a in self.drive.calls if "review-standards" in val(a, "--name")]
                self.assertIn(len(calls), range(2, 11), result)
                self.assertEqual(calls[0], calls[1])
                if len(replies) == 2:
                    self.assert_completed(result)
                else:
                    self.assertNotEqual(lead_run.exit_code(result["status"]), 0)
                    self.assertIn("沒有開始動作", json.dumps(result, ensure_ascii=False) + "".join(self.io.issue_comments(7)))

    def run_format(self, body=SNAP["body"], redone=None):
        self.setUp()
        self.io = FormatIO()
        self.io.body_at_limit = body
        self.io.redone = redone or dict(GOOD, task_hash="spec-r1")
        dispatch = self.dispatch

        def submit(argv):
            response = dispatch(argv)
            if self.io.head == "c" * 40 and "review-spec" in val(argv, "--name"):
                self.io.corrected = True
            return response

        self.dispatch = submit
        result = self.run_issue("缺少空值檢查")
        original = next(n for n in names(self.drive) if "review-spec" in n)
        return result, ["handoff_schema" in task and "spec-r1" in task for task in self.drive.tasks[original][1:]]

    def test_format_only_failure_at_limit_returns_to_original_reviewer(self):
        result, redone = self.run_format()
        self.assertEqual(redone, [True], result)
        self.assert_completed(result)
        self.assertTrue(self.io.corrected)
        self.assertEqual(len(self.drive.tasks[BUILDER]), 2)

    def test_unknown_cleanup_state_is_rechecked_without_remerging(self):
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
                        blockers=["進行中的 merge（MERGE_HEAD）不是 origin/agent 的目前版本，不提交；"
                                  "以 git merge --abort 還原後再執行同一指令"]))
        self.drive = chain_drive([conflict, stale, conflict, ok(GOOD_BUILD)])
        self.drive.on("test-writer", ok(WROTE), ok(WROTE), ok(dict(WROTE, red_commits=[])))
        result = self.run_issue()
        order = names(self.drive)
        builders = [i for i, n in enumerate(order) if n == BUILDER]
        self.assertEqual(len(builders), 4, result)
        solvers = [self.drive.calls[builders[i] + 1] for i in (0, 2)]
        for call in solvers:
            self.assertIn("test-writer", val(call, "--name"))
            self.assertEqual(val(call, "--gh-user"), "tw-acct")
        self.assertEqual(val(solvers[0], "--name"), val(solvers[1], "--name"))
        self.assert_completed(result)
