import json

from test_lead_local_weekly import LocalCase


class LocalWaitTest(LocalCase):
    def reports(self):
        return [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]

    def wait(self, seconds):
        super().wait(seconds)
        if self.reports() and not self.calls:
            self.polls += 1
            self.assertLess(self.polls, 10)
            self.codex(5)

    def test_resume_when_local_sample_recovers(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=["codex"])
        settings.write_text(json.dumps(policy))
        self.codex(99)
        self.claude(20)
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(len(self.reports()), 1, self.calls)
        self.assertEqual(rc, 0, result)
        self.assertGreater(self.polls, 0)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])
