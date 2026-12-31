import _paths
from test_lead_classification import ClassifiedScreens
from test_lead_restart import ScriptedCase


class StopTest(ScriptedCase):

    def test_stop_identity_combines_code_and_classification(self):
        self.screen = ClassifiedScreens([("none", "交接失敗"), ("seam", "交接失敗"),
                                         ("seam", "補件仍未成功")], launch=0)
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(rc, 2, result)
        self.assertEqual(self.screen.events, ["stop", "lead", "stop", "lead", "stop"])
