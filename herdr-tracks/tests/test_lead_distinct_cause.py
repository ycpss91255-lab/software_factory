from test_lead_restart import BEHIND, FORMAT, ScriptedCase


class LeadDistinctCauseTest(ScriptedCase):
    def test_each_distinct_cause_gets_its_own_lead(self):
        tmp = self.start([FORMAT, BEHIND])
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead", "stop", "lead"], result)
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
