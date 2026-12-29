import _paths
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens


class DenialSolvedTest(ScriptedCase):
    def test_program_continues_after_lead_solves_a_stuck_denial(self):
        self.screen = StuckScreens(solved=True)
        self.screen.prompts = {"builder": ["git push origin HEAD"] * 400}
        self.completed(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["lead"])
        self.assertGreaterEqual(self.screen.launch_wait, 90)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "esc")])
