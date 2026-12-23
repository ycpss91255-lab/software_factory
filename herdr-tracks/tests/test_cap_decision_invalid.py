from test_cap_decision import DECISION, CapScenario, decisions
from test_red_by_tester_chain import names


class InvalidCapDecisionTest(CapScenario):
    def test_missing_or_unsupported_kind_cannot_resume_from_cap(self):
        for kind in (None, "reject", "unknown"):
            with self.subTest(kind=kind):
                self.stop_at_cap()
                body = decisions.forwarded_comment("coordinator", DECISION, "2026-12-20", "https://example.org/issues/7")
                if kind:
                    body = body.replace(DECISION, f"{DECISION}\n類型：{kind}")
                self.io.comment(7, body)
                self.assertEqual(names(self.run_lead()), [])
