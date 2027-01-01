import json

from test_lead_local_weekly import LocalCase


class QuotaRerunTest(LocalCase):
    def check_rerun(self, review_first):
        path = self.root / "settings/role_switch.json"
        data = json.loads(path.read_text())
        data["value"]["priority"] = dict(code_review=["codex"], acceptance=["claude"])
        path.write_text(json.dumps(data))
        self.update(1, claude=1)
        self.assertEqual(self.cli(self.tmp)[0], 2)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.update(90 if review_first else 1, claude=1 if review_first else 90)
        self.assertEqual(self.cli(self.tmp)[0], 2)
        self.assertEqual(self.calls[1][1], "codex" if review_first else "claude")
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1, self.calls)
        self.assertIn("needs-coordinator", self.screen.issue_labels)
        self.update(90, claude=90)
        rc, result = self.cli(self.tmp)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
        self.assertNotIn("needs-coordinator", self.screen.issue_labels)

    def test_rerun_acceptance_first(self):
        self.check_rerun(False)

    def test_rerun_review_first(self):
        self.check_rerun(True)
