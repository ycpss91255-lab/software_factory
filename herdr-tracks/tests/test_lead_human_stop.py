import json

import _paths
from test_approvals import CLAUDE_TRUST_SCREEN
from test_lead_restart import FORMAT, ScriptedCase, ScriptedScreens


class LoginScreens(ScriptedScreens):
    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder") and not self.script:
            self.events.append("login")
            return 3, json.dumps(dict(status="blocked", reason="login_required", hint="該 CLI 尚未登入",
                                      screen="Please sign in to continue"))
        return super().drive(argv)


class TrustScreens(ScriptedScreens):
    def drive(self, argv):
        rc, raw = super().drive(argv)
        if rc == 3:
            name = argv[argv.index("--name") + 1]
            next(a for a in self.agents if a["name"] == name)["screen"] = CLAUDE_TRUST_SCREEN
            return rc, json.dumps(dict(status="blocked", reason="trust_folder", screen=CLAUDE_TRUST_SCREEN))
        return rc, raw


class LeadHumanStopTest(ScriptedCase):
    def test_login_stop_after_a_handled_cause_is_escalated_without_another_lead(self):
        self.screen = LoginScreens([FORMAT])
        result = self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["stop", "lead", "login"], result)
        self.assertEqual(self.screen.labels, ["ready-for-human"])
        self.assertEqual(self.screen.keys, [])
        self.assertEqual(getattr(self.screen, "waited", 0), 0)

    def test_trust_requires_human_immediately(self):
        self.screen = TrustScreens([])
        self.screen.prompts = {"builder": ["git status"]}
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.labels, ["ready-for-human"])
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.keys, [])
        self.assertEqual(getattr(self.screen, "waited", 0), 0)
