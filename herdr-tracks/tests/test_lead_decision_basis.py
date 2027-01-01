import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class DecisionBasisTest(ScriptedCase):
    def test_lead_decision_without_basis_does_not_resume(self):
        for basis, expected in (("依據：https://example.test/7\n", 0), ("依據：\n", 2), ("", 2)):
            with self.subTest(basis=basis):
                body = f"結論：續派。\nneeds_decision: none\n{basis}\n[decision:lead-0123456789abcdef]"
                self.screen = ClassifiedScreens([("none", "補件")], decisions=[body], launch=0)
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.events, ["stop", "lead"], result)
                self.assertEqual(rc, expected, result)
