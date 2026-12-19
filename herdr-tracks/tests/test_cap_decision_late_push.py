from test_cap_decision import BUILDER, CapScenario
from test_red_by_tester_chain import names


class LatePushCapTest(CapScenario):
    def test_push_after_the_unchanged_head_stop_is_reviewed_without_another_fix(self):
        self.reach_cap()
        first = names(self.run_lead())
        self.assertEqual(first[-1:], [BUILDER], first)
        self.io.head = "e" * 40
        drive = self.run_lead()
        order = names(drive)
        self.assertNotIn(BUILDER, order)
        self.assertFalse([name for name in order if "test-writer" in name], order)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        self.assertIn("e" * 12, drive.tasks[reviews[0]][0])
