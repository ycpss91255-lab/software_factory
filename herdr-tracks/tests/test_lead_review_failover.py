import json

from test_lead_local_weekly import LocalCase


class ReviewFailoverTest(LocalCase):
    def test_review_quota_stop_continues_with_next_vendor(self):
        self.codex(50)
        self.claude(20)
        answer = self.answer

        def limited(argv):
            if self.calls[-1] == ("review-spec", "codex"):
                return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                          reset_at=self.now + 5 * 86400, screen="You've hit your usage limit."))
            return answer(argv)

        self.answer = limited
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual([kind for role, kind in self.calls if role == "review-spec"], ["codex", "claude"], result)
        self.assertEqual([kind for role, kind in self.calls if role == "review-standards"], ["claude"])
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
        self.assertEqual(rc, 0, result)
        self.assertNotIn("needs-coordinator", self.screen.labels)
