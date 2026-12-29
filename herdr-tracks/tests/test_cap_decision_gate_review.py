from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, CapIO, CapScenario
from test_lead_run import SNAP
from test_red_by_tester_chain import names


class RepairedGateIO(CapIO):
    def pr_snapshot(self, pr):
        if self.head == "c" * 40:
            self.snap = SNAP
        return super().pr_snapshot(pr)


class RepairedGateCapTest(CapScenario):
    def test_fix_that_passes_the_gate_with_a_new_head_is_then_reviewed(self):
        with mock.patch.object(test_cap_decision, "CapIO", RepairedGateIO):
            self.reach_cap(gate=True)
        drive = self.run_lead(push="c" * 40)
        order = names(drive)
        self.assertIn(BUILDER, order)
        before = order[:order.index(BUILDER)]
        self.assertEqual(len(before), 2, order)
        self.assertTrue(all("test-writer" in name for name in before), order)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
