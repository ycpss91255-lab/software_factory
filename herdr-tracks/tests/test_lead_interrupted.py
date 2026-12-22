from test_lead_restart import FORMAT, ScriptedCase


class LeadInterruptedTest(ScriptedCase):
    def test_rerun_after_interrupted_lead_completes(self):
        tmp = self.start([FORMAT], [KeyboardInterrupt()])
        self.interrupted(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead"])
        self.completed(tmp)
