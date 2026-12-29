from test_lead_restart import FORMAT, ScriptedCase


class LeadLaunchFailureTest(ScriptedCase):
    def test_failed_launch_is_escalated_with_a_label(self):
        for outcome in (127, FileNotFoundError("claude")):
            with self.subTest(outcome=repr(outcome)):
                tmp = self.start([FORMAT], [outcome])
                result = self.escalated(tmp)
                self.assertEqual(self.screen.events, ["stop", "lead"], result)
