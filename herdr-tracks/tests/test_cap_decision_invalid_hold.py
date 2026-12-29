from test_cap_decision import decisions
from test_cap_decision_hold import HoldScenario
from test_red_by_tester_chain import names


class InvalidHoldTest(HoldScenario):
    def test_missing_or_other_kind_after_hold_stops_and_reports(self):
        for kind in (None, "reject", "skip", "scope_change", "seam_change", "destructive", "merge", "unknown"):
            with self.subTest(kind=kind):
                self.reach_hold()
                text = "請再修一次。"
                body = decisions.forwarded_comment("coordinator", text, "2026-12-20", "https://example.org/issues/7")
                if kind:
                    body = body.replace(text, f"{text}\n類型：{kind}")
                self.io.comment(7, body)
                before = len(self.io.records)
                self.assertEqual(names(self.run_lead()), [])
                self.assertGreater(len(self.io.records), before)
                self.assertIn("類型", self.io.records[-1]["body"])
