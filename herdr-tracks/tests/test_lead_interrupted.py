import _paths
from test_lead_restart import FORMAT, ScriptedCase
from test_lead_stuck_prompt import StuckScreens


class InterruptedScreens(StuckScreens):
    interrupted = False

    def drive(self, argv):
        if not self.interrupted and getattr(self, "waited", 0) == 30:
            self.interrupted = True
            raise KeyboardInterrupt
        return super().drive(argv)


class LeadInterruptedTest(ScriptedCase):
    def test_rerun_after_interrupted_lead_completes(self):
        tmp = self.start([FORMAT], [KeyboardInterrupt()])
        self.interrupted(tmp)
        self.assertEqual(self.screen.events, ["stop", "lead"])
        self.completed(tmp)

    def test_restart_preserves_prompt_action_and_elapsed_wait(self):
        for command, key in (("git status", "y"), ("git push origin HEAD", "esc")):
            with self.subTest(command=command):
                tmp = _paths.tmpdir()
                self.screen = InterruptedScreens(solved=True)
                self.screen.prompts = {"builder": [command] * 200}
                self.interrupted(tmp)
                self.assertTrue(self.screen.interrupted)
                self.assertEqual(self.screen.events, [])
                self.assertEqual(self.screen.keys, [("i7-codex-builder", key)])
                self.completed(tmp)
                self.assertEqual(self.screen.events, ["lead"])
                with self.subTest(check="keys"):
                    self.assertEqual(self.screen.keys, [("i7-codex-builder", key)])
                self.assertEqual(self.screen.launch_wait, 90)
