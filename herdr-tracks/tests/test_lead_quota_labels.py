import json

from test_lead_local_weekly import LocalCase


class QuotaLabelTest(LocalCase):
    def setUp(self):
        super().setUp()
        path = self.root / "settings/role_switch.json"
        data = json.loads(path.read_text())
        data["value"]["priority"] = dict(code_review=["codex"], acceptance=["claude"])
        path.write_text(json.dumps(data))
        self.polls = 0
        self.removed = []
        gh = self.screen.gh

        def record(args, env):
            if "--remove-label" in args and args[args.index("--remove-label") + 1] == "needs-coordinator":
                self.removed.append({role for role, _ in self.calls})
            return gh(args, env)

        self.screen.gh = record
        self.update(1, claude=1)

    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" not in self.screen.labels:
            return
        self.polls += 1
        self.assertLess(self.polls, 15, self.calls)
        if self.polls == 1:
            self.update(90 if self.review_first else 1, claude=1 if self.review_first else 90)
        elif len(self.calls) > 1:
            self.update(90, claude=90)

    def check_label(self, review_first):
        self.review_first = review_first
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertEqual(len(self.removed), 1, self.removed)
        self.assertIn("tester", self.removed[0])
        self.assertTrue({"review-spec", "review-standards"} & self.removed[0], self.removed)

    def test_label_stays_until_review_resumes(self):
        self.check_label(False)

    def test_label_stays_until_acceptance_resumes(self):
        self.check_label(True)
