from test_lead_restart import FORMAT, ScriptedCase


class JudgmentLimitTest(ScriptedCase):
    def test_volatile_evidence_does_not_reset_judgment(self):
        tmp = self.start([f"{FORMAT} 第 {i} 次 12:0{i} SHA {str(i) * 40}" for i in (1, 2)])
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead", "stop"], result)
        self.assertIn(rc, (2, 3))
        self.assertTrue(self.screen.labels)

    def test_same_step_cannot_launch_indefinitely_for_changing_reasons(self):
        tmp = self.start([f"停在{reason}，需要判斷" for reason in
                          ("格式", "同步", "審查", "測試", "交接", "分支", "規格", "清理", "派工", "驗收")])
        self.escalated(tmp)
        self.assertGreater(self.screen.events.count("lead"), 0)
        self.assertLess(self.screen.events.count("lead"), 10)
