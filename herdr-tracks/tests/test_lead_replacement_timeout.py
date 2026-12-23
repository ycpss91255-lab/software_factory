import _paths
from lead_run import UNRECOGNISED_GRACE_S
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens
from test_tester_approvals import RUN_SCREEN


class TimeoutTest(ScriptedCase):
    def test_replacement_timeout_starts_one_lead_before_escalating(self):
        self.screen = StuckScreens(solved=False)
        self.screen.prompts = {"builder": ["git diff", "git status"] * 200}
        self.screen.polls = 1
        self.screen.changed = RUN_SCREEN.format(cmd="git log")
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.keys, [])
        self.assertEqual(self.screen.events, ["lead"])
        self.assertGreaterEqual(self.screen.launch_wait, UNRECOGNISED_GRACE_S)
