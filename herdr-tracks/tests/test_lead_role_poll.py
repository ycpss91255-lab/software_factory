from test_lead_role_source import SourceCase


class PollTest(SourceCase):
    def reports(self):
        return [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]

    def test_resume_on_external_reset_in_same_run(self):
        self.update(0, login=False)
        self.stats["codex"]["remaining"] = 0
        self.stats["agy"]["logged_in"] = False
        self.idle = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertGreater(self.idle, 0)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
        self.assertEqual(len(self.reports()), 1, self.screen.comments)

    def wait(self, seconds):
        super().wait(seconds)
        if self.reports() and not self.calls:
            self.idle += seconds
            self.assertLessEqual(self.idle, 3600, "來源已重置，隊伍仍在等待")
            self.stats["codex"]["remaining"] = 95
