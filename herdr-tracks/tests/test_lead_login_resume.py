import json
import os

from test_lead_local_weekly import LocalCase


class LoginResumeTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.policy(allow_unknown=["agy"])
        self.codex(99)
        self.claude(20)
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=["codex", "agy"])
        settings.write_text(json.dumps(policy))
        answer = self.answer
        self.answer = lambda argv: (3, json.dumps(dict(status="blocked", reason="login_required")))
        self.polls = None
        self.assertEqual(self.dispatched(), [("builder", "agy")])
        self.answer = answer

    def dispatched(self):
        self.calls.clear()
        rc, result = self.cli(self.tmp)
        self.assertIn(rc, (0, 2, 3), result)
        return self.calls[:1]

    def elapse(self, kind, seconds):
        os.utime(self.box / f"login-required-{kind}", (self.now - seconds,) * 2)

    def wait(self, seconds):
        super().wait(seconds)
        if self.polls is not None and not self.calls:
            self.polls += 1
            self.assertLess(self.polls, 10, "agy 已可登入，隊伍仍在等待")
            if self.polls == 1:
                self.elapse("agy", 3660)

    def test_stopped_team_resumes_on_rerun_after_login_returns(self):
        self.assertEqual(self.dispatched(), [])
        self.elapse("agy", 3660)
        self.assertEqual(self.dispatched(), [("builder", "agy")])

    def test_waiting_team_resumes_after_login_returns(self):
        self.calls.clear()
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertGreater(self.polls, 0)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["agy"])
