import unittest

import _paths  # noqa: F401
import decisions
import lead
import lead_io
import lead_run
from test_cap_decision import BUILDER, CapIO
from test_lead_run import finding, make, ok
from test_red_by_tester_chain import CHAIN, chain_drive, names, val
from test_stale_verdict import SPEC_FAIL

CONFLICT = "PR #12 與 agent 落後 26 筆"
DECISION = "請再同步一次目標分支，更新提交後重新驗收。"


class BehindIO(CapIO):
    conflicts = 99
    cleanup = lead_io.LeadIO.cleanup

    def merge(self, issue, binding):
        if self.conflicts:
            self.conflicts -= 1
            raise lead_io.StaleBaseError(12, "agent", CONFLICT)
        return {"pr": 12, "head_sha": self.head[:12]}


class SyncLimitTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = BehindIO()
        self.heads = iter("bcdef0123456789")

    def run_lead(self, *reviews):
        drive = chain_drive()
        drive.on("review-spec", *[self.review(reason) for reason in reviews or (None,)])

        def dispatch(argv):
            result = drive(argv)
            if val(argv, "--name") == BUILDER:
                self.io.head = next(self.heads) * 40
            return result

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        result = lead.run_issue(7, self.io, max_failures=3)
        return drive, lead_run.exit_code(result["status"])

    def review(self, reason):
        if reason is None:
            return ok(finding("spec"))
        first, *rest = SPEC_FAIL["checks"]
        return ok(finding("spec", checks=[dict(first, reason=reason), *rest]))

    def syncs(self, drive):
        return [task for task in drive.tasks.get(BUILDER, []) if CONFLICT in task]

    def test_rerun_without_decision_after_sync_limit_does_not_sync_again(self):
        first, code = self.run_lead("缺少輸入驗證", None)
        self.assertEqual(code, 2)
        self.assertEqual(len(self.syncs(first)), 3, self.io.records[-1]["body"])
        again, code = self.run_lead()
        self.assertEqual(code, 2)
        self.assertEqual(self.syncs(again), [])
        self.assertRegex(self.io.records[-1]["body"], r"3\s*次")

    def test_return_after_sync_limit_sends_the_conflict_to_builder(self):
        first, code = self.run_lead()
        self.assertEqual(code, 2)
        self.assertEqual(len(self.syncs(first)), 3, self.io.records[-1]["body"])
        self.io.comment(7, decisions.coordinator_comment("return", "#823", DECISION, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, DECISION))
        self.io.conflicts = 0
        resumed, _ = self.run_lead()
        self.assertEqual(len(self.syncs(resumed)), 1, names(resumed))
        self.assertIn(DECISION, self.syncs(resumed)[0])

    def test_sync_does_not_use_up_the_review_limit(self):
        self.io.conflicts = 1
        drive, code = self.run_lead("缺少輸入驗證", "錯誤訊息不完整", None, "沒有處理空值", None)
        report = self.io.records[-1]["body"] if self.io.records else ""
        self.assertEqual(len(self.syncs(drive)), 1, report)
        fixes = [task for task in drive.tasks[BUILDER] if "沒有處理空值" in task]
        self.assertEqual(len(fixes), 1, report)
        self.assertEqual(code, 0, report)


if __name__ == "__main__":
    unittest.main()
