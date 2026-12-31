import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class UnrelatedChangeTest(ScriptedCase):
    def test_changes_outside_compared_sections_still_go_to_lead(self):
        self.screen = ClassifiedScreens([("none", "補件")], change=("上層：#1", "上層：#2"))
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(rc, 2, result)
        self.assertEqual(self.screen.events, ["stop", "lead"], result)
