import json

from test_lead_auto_roles import AutoCase


class UnknownResetTest(AutoCase):
    def test_high_snapshot_does_not_restart_exhausted_builder(self):
        self.update(90, agy=False)
        self.polls = 0
        self.answer = self.limited
        try:
            self.cli(self.tmp, wait_for_quota=True)
        except KeyboardInterrupt:
            pass
        self.assertEqual(self.calls, [("builder", "codex")])
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.assertEqual(self.polls, 2)

    def limited(self, argv):
        if len(self.calls) > 1:
            raise KeyboardInterrupt
        return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                  reset_at=None, screen="You've hit your usage limit."))

    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" in self.screen.labels:
            self.polls += 1
            if self.polls == 2:
                raise KeyboardInterrupt
