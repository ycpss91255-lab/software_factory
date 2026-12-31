import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class StopTest(ScriptedCase):
    def test_changed_issue_sections_override_local_classification(self):
        for change in [("做 demo", "改做報表"), ("demo 可用", "只需啟動"), ("介面X.py", "介面Y.py")]:
            for kind in ("none", "seam"):
                with self.subTest(change=change, kind=kind):
                    self.screen = ClassifiedScreens([(kind, "補件")], change=change)
                    rc, result = self.cli(_paths.tmpdir())
                    self.assertEqual(rc, 2, result)
                    self.assertEqual(self.screen.events, ["stop"], result)
