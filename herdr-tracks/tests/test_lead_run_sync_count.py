import unittest

import _paths  # noqa: F401
import decisions
import lead
import lead_io
import lead_run
from test_cap_decision import BUILDER, CapIO
from test_lead_run import finding, make, ok
from test_red_by_tester_chain import CHAIN, chain_drive, names, val
from test_stale_verdict import RUNNING, SPEC_FAIL


class SyncIO(CapIO):
    def merge(self, issue, binding):
        raise lead_io.MergeConflictError(12, "agent", "CONFLICTING")


class SyncCountTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = SyncIO()
        self.heads = iter("bcdef0123456789")

    def run_lead(self, returns=0, pause=False):
        drive = chain_drive()
        failures = [ok(finding("spec", checks=[dict(SPEC_FAIL["checks"][0], reason=reason),
                                               *SPEC_FAIL["checks"][1:]]))
                    for reason in ("缺少輸入驗證", "錯誤訊息不完整", "沒有處理空值")]
        passed = ok(finding("spec"))
        drive.on("review-spec", *failures[:returns], passed, RUNNING if pause else passed)

        def dispatch(argv):
            result = drive(argv)
            if val(argv, "--name") == BUILDER:
                self.io.head = next(self.heads) * 40
            return result

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        if pause:
            with self.assertRaises(lead_run.Waiting):
                lead.run_issue(7, self.io, max_failures=3)
            return drive
        result = lead.run_issue(7, self.io, max_failures=3)
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        return drive

    def test_first_conflict_after_three_review_returns_dispatches_builder(self):
        drive = self.run_lead(returns=3)
        reviews = [i for i, name in enumerate(names(drive)) if "review-spec" in name]
        self.assertGreaterEqual(len(reviews), 4, (names(drive), self.io.records[-1]["body"]))
        self.assertIn(BUILDER, names(drive)[reviews[3]:], self.io.records[-1]["body"])
        self.assertIn("origin/agent", drive.tasks[BUILDER][4])

    def test_restart_counts_only_actual_sync_dispatches_toward_reported_limit(self):
        first = self.run_lead(returns=1, pause=True)
        self.assertEqual(names(first).count(BUILDER), 3)
        self.assertIn("origin/agent", first.tasks[BUILDER][-1])
        resumed = self.run_lead()
        report = self.io.records[-1]["body"]
        self.assertEqual(names(resumed).count(BUILDER), 2, report)
        for task in resumed.tasks[BUILDER]:
            self.assertIn("origin/agent", task)
        self.assertIn("base", report)
        self.assertRegex(report, r"3\s*次")

    def test_return_after_sync_limit_dispatches_builder_before_review(self):
        first = self.run_lead()
        self.assertEqual(names(first).count(BUILDER), 4)
        self.assertIn("base", self.io.records[-1]["body"])
        decision = "請再次合併目標分支，更新提交後重新驗收。"
        self.io.comment(7, decisions.coordinator_comment("return", "#823", decision, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, decision))
        resumed = self.run_lead()
        order = [name for name in names(resumed) if "test-writer" not in name]
        self.assertEqual(order[:1], [BUILDER], order)
        self.assertIn("origin/agent", resumed.tasks[BUILDER][0])
        self.assertTrue(any("review-spec" in name for name in order[1:]), order)
