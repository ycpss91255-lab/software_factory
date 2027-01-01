import json

from test_lead_local_weekly import LocalCase


class QuotaOrderTest(LocalCase):
    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" not in self.screen.labels:
            return
        self.polls += 1
        self.assertLess(self.polls, 15, self.calls)
        if self.polls == 1:
            self.assertFalse(self.reviewers())
            self.assertNotIn(("tester", "claude"), self.calls)
            self.update(90 if self.review_first else 1, claude=1 if self.review_first else 90)
        elif len(self.calls) > 1:
            self.update(90, claude=90)

    def check_order(self, review_first):
        self.polls = 0
        self.review_first = review_first
        path = self.root / "settings/role_switch.json"
        data = json.loads(path.read_text())
        data["value"]["priority"] = dict(code_review=["codex"], acceptance=["claude"])
        path.write_text(json.dumps(data))
        self.update(1, claude=1)
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertEqual(self.calls[1][1], "codex" if review_first else "claude")
        self.assertIn(("tester", "claude"), self.calls)
        self.assertIn(("review-spec", "codex"), self.calls)
        self.assertIn(("review-standards", "codex"), self.calls)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.assertNotIn("needs-coordinator", self.screen.issue_labels)

    def test_acceptance_first(self):
        self.check_order(False)

    def test_review_first(self):
        self.check_order(True)
