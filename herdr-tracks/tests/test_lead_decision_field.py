import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class StopTest(ScriptedCase):
    def test_lead_cannot_record_decisions_outside_local_classes(self):
        for kind in ("none", "seam", "scope", "acceptance", "permission", "irreversible", "rule", "unknown", None):
            with self.subTest(kind=kind):
                field = f"needs_decision: {kind}\n" if kind else ""
                body = f"結論：續派。\n{field}依據：https://example.test/7\n\n[decision:lead-0123456789abcdef]"
                self.screen = ClassifiedScreens([("none", "補件")], decisions=[body], launch=0)
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.events, ["stop", "lead"])
                self.assertEqual(rc, 0 if kind in ("none", "seam") else 2, result)
