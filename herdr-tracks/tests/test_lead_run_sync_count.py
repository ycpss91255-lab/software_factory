import unittest

import _paths  # noqa: F401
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
