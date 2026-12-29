from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, CapScenario, decisions
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import chain_drive, names


class HoldScenario(CapScenario):
    def reach_hold(self, gate=False):
        self.reach_cap(gate)
        wrong = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["缺少邊界案例"]))
        drive = chain_drive(builder=[wrong, ok(dict(wrong[1]["result"], needs_decision="permission"))])
        with mock.patch.object(test_cap_decision, "chain_drive", return_value=drive):
            order = names(self.run_lead())
        self.assertEqual(order.count(BUILDER), 2, order)
        self.assertEqual(order[-1], BUILDER)
        self.assertIn("第 2 次回報測試有誤", self.io.records[-1]["body"])


class HoldApprovalTest(HoldScenario):
    def test_approve_supersedes_tests_wrong_hold(self):
        for gate in (False, True):
            with self.subTest(failing_gate=gate):
                self.reach_hold(gate)
                text = "請重審現有版本。"
                self.io.comment(7, decisions.coordinator_comment("approve", "#714", text, "2026-12-20"))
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
                    self.assertIn(text, task)
