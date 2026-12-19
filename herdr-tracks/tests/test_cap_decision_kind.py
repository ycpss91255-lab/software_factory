from unittest import mock

import _paths
import lead_io
from test_cap_decision import BUILDER, CapIO, CapScenario, decisions
from test_lead_run import GOOD_BODY, SNAP
from test_red_by_tester_chain import names


class CapDecisionKindTest(CapScenario):
    def test_approve_survives_read_failure_before_first_review(self):
        for read in ("pr_binding", "pr_snapshot"):
            for gate in (False, True):
                with self.subTest(read=read, failing_gate=gate):
                    self.tmp = _paths.tmpdir()
                    self.io = CapIO()
                    self.io.snap = dict(SNAP, body=GOOD_BODY.replace("Closes #7", ""))
                    initial = names(self.run_lead())
                    self.assertFalse(any("review-" in name for name in initial), initial)
                    report = self.io.records[-1]["body"]
                    self.assertIn("超過上限", report)
                    self.assertIn("closes_exactly_one", report)
                    text = "保留現有版本，重新驗收。"
                    self.io.comment(7, decisions.coordinator_comment("approve", "#714", text, "2026-12-20"))
                    with mock.patch.object(self.io, read, side_effect=lead_io.GhError("暫時無法讀取")):
                        self.assertEqual(names(self.run_lead()), [])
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
                        task = drive.tasks[reviews[0]][0]
                        self.assertIn("a" * 12, task)
                        self.assertIn(text, task)

    def test_approve_reopens_review_on_same_head_only_if_gates_pass(self):
        for gate in (False, True):
            with self.subTest(failing_gate=gate):
                self.stop_at_cap(gate)
                text = "依原驗收條件處理。"
                self.io.comment(7, decisions.coordinator_comment("approve", "#714", text, "2026-12-20"))
                drive = self.run_lead()
                order = names(drive)
                self.assertNotIn(BUILDER, order)
                self.assertFalse([name for name in order if "test-writer" in name], order)
                if gate:
                    self.assertEqual(order, [])
                    self.assertIn("closes_exactly_one", self.io.records[-1]["body"])
                else:
                    reviews = [name for name in order if "review-spec" in name]
                    self.assertEqual(len(reviews), 1, order)
                    task = drive.tasks[reviews[0]][0]
                    self.assertIn("b" * 12, task)
                    self.assertIn(text, task)
