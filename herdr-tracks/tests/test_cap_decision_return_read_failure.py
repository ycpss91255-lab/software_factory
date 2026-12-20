from unittest import mock

import _paths
import lead_io
from test_cap_decision import BUILDER, CapIO, CapScenario, decisions
from test_lead_run import GOOD_BODY, SNAP
from test_red_by_tester_chain import names


class ReturnReadFailureTest(CapScenario):
    def test_return_survives_read_failure_after_fix_before_first_review(self):
        for read in ("pr_binding", "pr_snapshot"):
            for gate in (False, True):
                with self.subTest(read=read, failing_gate=gate):
                    self.tmp = _paths.tmpdir()
                    self.io = CapIO()
                    self.io.snap = dict(SNAP, body=GOOD_BODY.replace("Closes #7", ""))
                    initial = names(self.run_lead())
                    self.assertFalse(any("review-" in name for name in initial), initial)
                    self.assertIn("超過上限", self.io.records[-1]["body"])
                    text = "請依閘門回饋再修正一輪。"
                    self.io.comment(7, decisions.coordinator_comment("return", "#714", text, "2026-12-20"))
                    with mock.patch.object(self.io, read, side_effect=lead_io.GhError("暫時無法讀取")):
                        fixed = names(self.run_lead(push="c" * 40))
                    self.assertEqual(fixed.count(BUILDER), 1, fixed)
                    self.assertEqual(self.io.head, "c" * 40)
                    self.assertIn("暫時無法讀取", self.io.records[-1]["body"])
                    if not gate:
                        self.io.snap = SNAP
                    drive = self.run_lead()
                    order = names(drive)
                    self.assertNotIn(BUILDER, order)
                    self.assertFalse(any("test-writer" in name for name in order), order)
                    if gate:
                        self.assertEqual(order, [])
                        self.assertIn("closes_exactly_one", self.io.records[-1]["body"])
                    else:
                        reviews = [name for name in order if "review-spec" in name]
                        self.assertEqual(len(reviews), 1, order)
                        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
