import json

from test_lead_local_weekly import LocalCase


class QuotaFailoverTest(LocalCase):
    def test_builder_quota_stop_continues_with_next_vendor(self):
        self.policy(allow_unknown=["agy"])
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=["codex", "agy"])
        settings.write_text(json.dumps(policy))
        self.codex(50)
        self.claude(20)
        answer = self.answer

        def limited(argv):
            if self.calls[-1] == ("builder", "codex"):
                return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                          reset_at=self.now + 5 * 86400, screen="You've hit your usage limit."))
            return answer(argv)

        self.answer = limited
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex", "agy"], result)
        self.assertEqual(rc, 0, result)
        self.assertNotIn("needs-coordinator", self.screen.labels)
