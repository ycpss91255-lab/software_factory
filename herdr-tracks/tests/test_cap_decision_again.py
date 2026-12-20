from test_cap_decision import BUILDER, CapScenario, decisions, lead_run
from test_red_by_tester_chain import names


NEXT_DECISION = "上一輪沒有推送任何修改，允許再一輪修正，builder 必須推送新的 commit。"


class NextDecisionCapTest(CapScenario):
    def test_new_decision_after_the_unchanged_head_stop_dispatches_the_fix_again(self):
        self.reach_cap()
        first = names(self.run_lead())
        self.assertEqual(first[-1:], [BUILDER], first)
        self.io.comment(7, decisions.coordinator_comment("return", "#714", NEXT_DECISION, "2026-12-20"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, NEXT_DECISION))
        drive = self.run_lead(push="c" * 40)
        order = names(drive)
        self.assertIn(BUILDER, order)
        fix = order[:order.index(BUILDER) + 1]
        self.assertEqual(len(fix), 3, order)
        for name in fix:
            task = drive.tasks[name][0]
            self.assertIn(NEXT_DECISION, task)
            self.assertIn("新程式碼還有問題", task)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
