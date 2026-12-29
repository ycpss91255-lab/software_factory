import _paths
from test_lead_grace import UnknownScreens
from test_lead_restart import ScriptedCase


class ReportedGraceTest(ScriptedCase):
    def test_same_task_gets_full_grace_after_unknown_screen_report(self):
        tmp = _paths.tmpdir()
        self.screen = UnknownScreens(recover=False)
        for attempt in (1, 2):
            result = self.escalated(tmp)
            self.assertEqual(self.screen.waited, 90 * attempt)
            self.assertEqual(self.screen.issue_labels, {"needs-coordinator"})
            self.assertIn("needs-coordinator", result.get("session_message") or "")
            self.assertEqual(self.screen.events, [])
