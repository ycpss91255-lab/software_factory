from test_cap_decision import DECISION, CapScenario, decisions
from test_red_by_tester_chain import names


class OtherKindCapTest(CapScenario):
    def test_other_known_kinds_cannot_resume_from_either_cap(self):
        for gate in (False, True):
            for kind in ("skip", "scope_change", "seam_change", "destructive", "merge"):
                with self.subTest(failing_gate=gate, kind=kind):
                    self.stop_at_cap(gate)
                    self.io.comment(7, decisions.decision_comment("owner", kind, "#714", DECISION, "2026-12-20"))
                    self.assertEqual(names(self.run_lead()), [])
