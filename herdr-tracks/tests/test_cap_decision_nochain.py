import copy
from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, DECISION, CapScenario
from test_red_by_tester_chain import CHAIN, names


class NoWriterCapTest(CapScenario):
    def test_without_test_writer_the_builder_fixes_before_the_review(self):
        legacy = copy.deepcopy(CHAIN)
        del legacy["accounts"]["test_writer"]
        with mock.patch.object(test_cap_decision, "CHAIN", legacy):
            self.reach_cap()
            drive = self.run_lead(push="c" * 40)
        order = names(drive)
        self.assertEqual(order[:1], [BUILDER], order)
        self.assertEqual(order.count(BUILDER), 1, order)
        self.assertFalse([name for name in order if "test-writer" in name], order)
        task = drive.tasks[BUILDER][0]
        self.assertIn(DECISION, task)
        self.assertIn("新程式碼還有問題", task)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
