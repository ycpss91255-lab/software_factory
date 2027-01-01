import json

from test_lead_local_weekly import LocalCase


class LoginTest(LocalCase):
    def test_login_screen_prevents_redispatch_until_success(self):
        self.codex(10)
        self.claude(10)
        settings = self.root / "settings/role_switch.json"
        data = json.loads(settings.read_text())
        data["value"]["priority"] = dict(coding=["codex"])
        settings.write_text(json.dumps(data))
        answer = self.answer
        self.answer = lambda argv: (3, json.dumps(dict(status="blocked", reason="login_required")))
        rc, result = self.cli(self.tmp)
        self.assertIn(rc, (2, 3), result)
        self.assertEqual(self.calls, [("builder", "codex")])
        self.calls.clear()
        self.answer = answer
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.calls, [], result)
        self.assertIn(rc, (2, 3))
        self.policy()
        self.completed(self.tmp)
        self.assertEqual(self.calls[0], ("builder", "codex"))
        self.assertEqual(set(self.reviewers()), {"codex"})
