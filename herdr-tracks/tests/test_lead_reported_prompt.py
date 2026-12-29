import _paths
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens


class ReportedPromptTest(ScriptedCase):
    def test_rerun_after_report_waits_again_without_resending_the_key(self):
        for command, key in (("git status", "y"), ("git push origin HEAD", "esc")):
            with self.subTest(command=command):
                tmp = _paths.tmpdir()
                self.screen = StuckScreens(solved=False)
                self.screen.prompts = {"builder": [command] * 400}
                for attempt in (1, 2):
                    self.escalated(tmp)
                    self.assertEqual(self.screen.keys, [("i7-codex-builder", key)])
                    self.assertEqual(self.screen.events, ["lead"])
                    self.assertEqual(self.screen.waited, 90 * attempt)
