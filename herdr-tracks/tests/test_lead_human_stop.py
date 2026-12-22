import json

import _paths
from test_lead_restart import FORMAT, ScriptedCase, ScriptedScreens


class LoginScreens(ScriptedScreens):
    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder") and not self.script:
            self.events.append("login")
            return 3, json.dumps(dict(status="blocked", reason="login_required", hint="該 CLI 尚未登入",
                                      screen="Please sign in to continue"))
        return super().drive(argv)


class LeadHumanStopTest(ScriptedCase):
    def test_login_stop_after_a_handled_cause_is_escalated_without_another_lead(self):
        self.screen = LoginScreens([FORMAT])
        result = self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["stop", "lead", "login"], result)
