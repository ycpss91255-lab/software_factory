from test_lead_weekly_release import ReleaseCase


class WeeklyResumeTest(ReleaseCase):
    def test_only_builder_resumes_after_reset_with_one_report(self):
        self.coding("codex")
        self.limit("codex", 300)
        self.codex(100, age=600)
        self.claude(20)
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.assertGreaterEqual(self.polls, 2)
        self.assertEqual(rc, 0, result)

    def wait(self, seconds):
        super().wait(seconds)
        if not self.calls and "needs-coordinator" in self.screen.labels:
            self.polls += 1
            if self.polls == 2:
                self.codex(100, reset=-60)
            self.assertLess(self.polls, 6, "週額度已重置，唯一人選仍未啟動")
