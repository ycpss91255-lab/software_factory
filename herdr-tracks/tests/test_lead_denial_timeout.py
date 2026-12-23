import _paths
from lead_run import UNRECOGNISED_GRACE_S
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens


class TimeoutTest(ScriptedCase):
    def test_denial_timeout_starts_one_lead_before_escalating(self):
        self.screen = StuckScreens(solved=False)
        self.screen.prompts = {"builder": ["git push origin HEAD"] * 400}
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["lead"])
        self.assertGreaterEqual(self.screen.launch_wait, UNRECOGNISED_GRACE_S)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "esc")])
