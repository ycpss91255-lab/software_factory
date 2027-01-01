import json

from test_approvals import CLAUDE_TRUST_SCREEN
from test_lead_local_weekly import LocalCase


class QuotaExitTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.codex(99)
        self.claude(99)
        self.exhausted("agy")
        path = self.root / "settings/role_acceptance.json"
        path.write_text(json.dumps(dict(key="role_acceptance", value="claude")))
        self.polls = 0

    def wait(self, seconds):
        super().wait(seconds)
        self.polls += 1
        self.assertLess(self.polls, 15, self.calls)
        if self.screen.labels:
            self.codex(10)
            self.exhausted("claude", -60)
            self.claude(10)

    def test_fixed_acceptance_and_review_resume(self):
        self.exhausted("claude", 5 * 86400)
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertIn(("tester", "claude"), self.calls)
        self.assertCountEqual(self.reviewers(), ["codex", "codex"])

    def test_trust_stop_emits_escalation_while_review_waits(self):
        answer = self.answer

        def trust(argv):
            if self.calls[-1][0] == "tester":
                return 3, json.dumps(dict(status="blocked", reason="trust_folder", screen=CLAUDE_TRUST_SCREEN))
            return answer(argv)

        self.answer = trust
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertIn((rc, result["status"]), [(2, "blocked"), (3, "needs-decision")])
        self.assertIn("ready-for-human", self.screen.labels)
        self.assertIn("trust_folder", json.dumps(result) + "".join(self.screen.comments))
