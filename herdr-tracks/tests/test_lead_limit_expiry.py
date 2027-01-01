import json
import os
import subprocess

from test_lead_weekly_release import ReleaseCase


class LimitExpiryTest(ReleaseCase):
    def test_retry_after_hour_restarts_timer_if_exhausted_again(self):
        self.policy(allow_unknown=["agy"])
        self.coding("codex", "agy")
        self.codex(99)
        self.claude(20)
        self.limit("agy", 3660)
        self.answer = self.limited
        self.cli(self.tmp)
        self.assertEqual(self.calls, [("builder", "agy")])
        self.cli(self.tmp)
        self.assertEqual(self.calls, [("builder", "agy")])

    def limited(self, argv):
        if len(self.calls) > 1:
            self.fail("額度再次用盡後立即重派")
        return 3, json.dumps(dict(status="blocked", reason="quota", kind="agy",
                                  reset_at=None, screen="Usage limit reached"))

    def test_command_quota_available_after_hour(self):
        self.coding("codex", "agy")
        self.limit("codex", 3660)
        self.update(85)
        stats = (self.root / "weekly-quota.json").read_text()
        (self.root / "weekly-quota.json").unlink()
        os.environ["HERDR_TRACKS_WEEKLY_QUOTA_COMMAND"] = "fixture-weekly-quota"
        run = self.screen.run

        def query(argv, **kw):
            if argv[0] == "fixture-weekly-quota":
                return subprocess.CompletedProcess(argv, 0, stats, "")
            return run(argv, **kw)

        self.screen.run = query
        self.cli(self.tmp)
        self.assertEqual(self.calls[:1], [("builder", "codex")])
