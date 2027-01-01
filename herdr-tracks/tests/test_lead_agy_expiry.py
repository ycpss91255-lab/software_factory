import json

from test_lead_local_weekly import LocalCase


class AgyExpiryTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.policy(allow_unknown=["agy"])
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=["codex", "agy"])
        settings.write_text(json.dumps(policy))
        self.codex(99)
        self.claude(20)
        self.polls = 0

    def reports(self):
        return [body for body in self.screen.comments if "quota" in body.lower() or "額度" in body]

    def wait(self, seconds):
        super().wait(seconds)
        if self.reports() and not self.calls:
            self.polls += 1
            self.assertLess(self.polls, 10, "agy 限制已到期，隊伍仍在等待")
            self.exhausted("agy", -60)

    def test_consented_agy_resumes_after_block_expires(self):
        self.exhausted("agy")
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertGreater(self.polls, 0)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy"])
        self.assertEqual(len(self.reports()), 1)
