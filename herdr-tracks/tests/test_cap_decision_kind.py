from test_cap_decision import BUILDER, CapScenario, decisions
from test_red_by_tester_chain import names


class CapDecisionKindTest(CapScenario):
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
