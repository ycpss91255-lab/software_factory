from test_lead_auto_roles import AutoCase


class ResumeTest(AutoCase):
    def test_report_once_then_resume(self):
        self.update(0, login=False, claude=0)
        for _ in range(2):
            rc, result = self.cli(self.tmp)
            self.assertEqual(self.calls, [], result)
            self.assertIn(rc, (2, 3))
        reports = [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]
        self.assertEqual(len(reports), 1, self.screen.comments)
        self.assertIn("needs-coordinator", self.screen.labels)
        self.update(95)
        self.completed(self.tmp)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
