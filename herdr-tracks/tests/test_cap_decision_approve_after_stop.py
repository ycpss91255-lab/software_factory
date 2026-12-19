from test_cap_decision import BUILDER, CapScenario, decisions
from test_red_by_tester_chain import names


LATER = "上一輪沒有推送任何修改，請依原驗收條件處理。"


class ApproveAfterStopTest(CapScenario):
    def test_new_approve_after_the_stop_reviews_the_same_head_without_a_fix(self):
        self.reach_cap()
        first = names(self.run_lead())
        self.assertEqual(first[-1:], [BUILDER], first)
        self.io.comment(7, decisions.coordinator_comment("approve", "#714", LATER, "2026-12-20"))
        drive = self.run_lead()
        order = names(drive)
        self.assertNotIn(BUILDER, order)
        self.assertFalse([name for name in order if "test-writer" in name], order)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        task = drive.tasks[reviews[0]][0]
        self.assertIn("b" * 12, task)
        self.assertIn(LATER, task)
