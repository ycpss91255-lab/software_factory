from test_lead_role_source import SourceCase


class WaitTest(SourceCase):
    def reports(self):
        return [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]

    def wait(self, seconds):
        super().wait(seconds)
        if self.reports() and not self.calls:
            self.polls += 1
            self.assertLess(self.polls, 10)
            self.stats["codex"]["remaining"] = None if self.polls == 1 else 95

    def test_wait_through_unknown_until_eligible(self):
        self.stats["codex"]["remaining"] = 0
        self.stats["agy"]["logged_in"] = False
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertGreaterEqual(self.polls, 2)
        self.assertEqual(len(self.reports()), 1)
        self.assertEqual([k for r, k in self.calls if r == "builder"], ["codex"])
