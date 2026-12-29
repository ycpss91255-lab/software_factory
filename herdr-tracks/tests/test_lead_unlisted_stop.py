import _paths
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens


class KeyFailureScreens(StuckScreens):
    def __call__(self, argv):
        if argv[:2] == ["pane", "send-keys"]:
            return 1, ""
        return super().__call__(argv)


class UnlistedStopTest(ScriptedCase):
    def test_failed_key_delivery_starts_one_lead_then_continues_or_escalates(self):
        for solved in (True, False):
            with self.subTest(solved=solved):
                self.screen = KeyFailureScreens(solved)
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.events, ["lead"], result)
                self.assertEqual(rc, 0 if solved else 2, result)
                self.assertEqual(self.screen.built, solved)
                self.assertEqual(self.screen.labels, [] if solved else ["needs-coordinator"])
                self.assertLess(self.screen.polls, 500)
