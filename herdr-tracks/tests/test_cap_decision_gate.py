from test_cap_decision import BUILDER, DECISION, CapScenario
from test_red_by_tester_chain import names


class GateCapTest(CapScenario):
    def test_gate_cap_forwards_last_gate_failure_to_writers_and_builder(self):
        self.reach_cap(gate=True)
        drive = self.run_lead()
        order = names(drive)
        self.assertIn(BUILDER, order)
        self.assertEqual(order[-1], BUILDER)
        self.assertEqual(len(order[:-1]), 2)
        for name in order[:-1]:
            self.assertIn("test-writer", name)
        for name in order:
            task = drive.tasks[name][0]
            self.assertIn(DECISION, task)
            self.assertIn("closes_exactly_one", task)
