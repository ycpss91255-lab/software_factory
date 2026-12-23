import _paths
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens
from test_tester_approvals import RUN_SCREEN


class ReplacementSolvedTest(ScriptedCase):
    def test_program_continues_after_lead_solves_changing_prompts(self):
        self.screen = StuckScreens(solved=True)
        self.screen.prompts = {"builder": ["git diff", "git status"] * 200}
        self.screen.polls = 1
        self.screen.changed = RUN_SCREEN.format(cmd="git log")
        self.completed(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["lead"])
        self.assertGreaterEqual(self.screen.launch_wait, 90)
        self.assertEqual(self.screen.keys, [])
