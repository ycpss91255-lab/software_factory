import json

from test_lead_local_weekly import LocalCase


class ClaudeResetTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.policy(allow_unknown=["claude"])
        acceptance = self.root / "settings/role_acceptance.json"
        acceptance.write_text(json.dumps(dict(key="role_acceptance", value="codex")))
        self.codex(99)
        self.exhausted("agy")
        self.exhausted("claude")
        self.polls = None

    def wait(self, seconds):
        super().wait(seconds)
        if self.polls is not None and "needs-coordinator" in self.screen.labels:
            self.polls += 1
            self.assertLess(self.polls, 12, self.calls)
            if self.polls == 1:
                self.assertEqual(self.reviewers(), [])
                self.exhausted("claude", -60)

    def check_completed(self, wait):
        rc, result = self.cli(self.tmp, wait_for_quota=wait)
        self.assertCountEqual([(r, k) for r, k in self.calls if r in ("review-spec", "review-standards")],
                              [("review-spec", "claude"), ("review-standards", "claude")])
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)

    def test_reset_during_wait_without_cache(self):
        self.polls = 0
        self.check_completed(True)
        self.assertGreater(self.polls, 0)

    def test_rerun_after_reset_without_cache(self):
        rc, result = self.cli(self.tmp)
        self.assertIn(rc, (2, 3), result)
        self.assertEqual(self.reviewers(), [])
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.exhausted("claude", -60)
        self.check_completed(False)
