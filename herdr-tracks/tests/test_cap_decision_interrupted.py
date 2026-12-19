from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, CapScenario, decisions
from test_lead_run import ok
from test_red_by_tester_chain import WROTE, chain_drive, names


LATEST = "接受目前的修改，依原驗收條件重審。"


class InterruptedReturnTest(CapScenario):
    def assert_approve(self, gate):
        self.io.comment(7, decisions.coordinator_comment("approve", "#714", LATEST, "2026-12-20"))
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
            self.assertIn("b" * 12, task)
            self.assertIn(LATEST, task)

    def test_approve_after_blocked_writer_rechecks_gates_without_fix(self):
        for gate in (False, True):
            with self.subTest(failing_gate=gate):
                self.reach_cap(gate)
                drive = chain_drive()
                drive.on("test-writer", ok(dict(WROTE, status="blocked_real", blockers=["缺少驗收範例"])))
                with mock.patch.object(test_cap_decision, "chain_drive", return_value=drive):
                    first = names(self.run_lead())
                self.assertEqual(len(first), 1, first)
                self.assertIn("test-writer", first[0])
                self.assertIn("缺少驗收範例", self.io.records[-1]["body"])
                self.assert_approve(gate)
