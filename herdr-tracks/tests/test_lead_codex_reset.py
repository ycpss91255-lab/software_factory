import json

from test_lead_local_weekly import LocalCase


class CodexResetTest(LocalCase):
    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" in self.screen.labels:
            self.polls += 1
            self.assertLess(self.polls, 12, self.calls)
            if self.polls == 1:
                self.assertEqual(self.reviewers(), [])
                self.exhausted("codex", -60)

    def test_reset_during_wait_without_sessions(self):
        self.polls = 0
        self.policy(allow_unknown=["codex"])
        acceptance = self.root / "settings/role_acceptance.json"
        acceptance.write_text(json.dumps(dict(key="role_acceptance", value="claude")))
        self.claude(99)
        self.exhausted("agy")
        answer = self.answer

        def exhaust_after_build(argv):
            result = answer(argv)
            if self.calls[-1][0] == "builder":
                self.exhausted("codex")
            return result

        self.answer = exhaust_after_build
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertGreater(self.polls, 0)
        self.assertCountEqual([(r, k) for r, k in self.calls if r in ("review-spec", "review-standards")],
                              [("review-spec", "codex"), ("review-standards", "codex")])
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
