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
