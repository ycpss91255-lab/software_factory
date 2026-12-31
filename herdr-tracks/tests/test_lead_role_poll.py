from test_lead_role_source import SourceCase


class PollTest(SourceCase):
    def test_resume_on_external_reset_in_same_run(self):
        self.update(0, login=False)
        self.stats["codex"]["remaining"] = 0
        self.stats["agy"]["logged_in"] = False
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertGreater(self.polls, 0)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
        reports = [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]
        self.assertEqual(len(reports), 1, self.screen.comments)

    def wait(self, seconds):
        super().wait(seconds)
        if seconds == 30 and not self.calls:
            self.polls += 1
            self.assertLessEqual(self.polls, 3, "來源已重置，隊伍仍在等待")
            self.stats["codex"]["remaining"] = 95
