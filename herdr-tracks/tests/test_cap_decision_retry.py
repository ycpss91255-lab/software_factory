from test_cap_decision import BUILDER, DECISION, CapScenario, lead_run
from test_red_by_tester_chain import names


class CapRetryTest(CapScenario):
    def test_unchanged_head_stops_and_same_decision_cannot_retry(self):
        for external_push in (False, True):
            with self.subTest(external_push=external_push):
                self.reach_cap()
                if external_push:
                    self.io.head = "d" * 40
                first = names(self.run_lead())
                self.assertIsNone(lead_run.apply_decision(self.io, 7, DECISION))
                second = names(self.run_lead())
                self.assertEqual(first.count(BUILDER), 1, first)
                self.assertEqual(first[-1], BUILDER)
                self.assertTrue(all("test-writer" in name for name in first[:-1]))
                self.assertEqual(second, [])
