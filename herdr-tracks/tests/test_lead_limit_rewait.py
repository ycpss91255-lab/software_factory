import json
import os

from test_lead_weekly_release import ReleaseCase


class LimitRewaitTest(ReleaseCase):
    def test_failed_hourly_retry_keeps_waiting_with_one_report(self):
        self.coding("codex")
        self.codex(10, age=600)
        self.claude(20)
        self.polls = 0
        self.answer = self.limited
        try:
            self.cli(self.tmp, wait_for_quota=True)
        except KeyboardInterrupt:
            pass
        self.assertEqual(self.calls, [("builder", "codex")] * 2)
        self.assertEqual(self.polls, 6)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)

    def limited(self, argv):
        if len(self.calls) > 2:
            raise KeyboardInterrupt
        return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                  reset_at=None, screen="You've hit your usage limit."))

    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" in self.screen.labels:
            self.polls += 1
            if self.polls == 2:
                os.utime(self.box / "quota-codex.json", (self.now - 3660,) * 2)
            if self.polls == 6:
                raise KeyboardInterrupt
