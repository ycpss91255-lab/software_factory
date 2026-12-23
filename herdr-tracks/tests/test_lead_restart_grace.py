import _paths
from test_lead_grace import UnknownScreens
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens
from test_tester_approvals import RUN_SCREEN


class RestartGraceTest(ScriptedCase):
    def interrupt_after_30_seconds(self, tmp):
        drive = self.screen.drive
        stops = []

        def interrupting(argv):
            if not stops and getattr(self.screen, "waited", 0) == 30:
                stops.append("interrupt")
                raise KeyboardInterrupt
            return drive(argv)

        self.screen.drive = interrupting
        self.interrupted(tmp)
        self.assertEqual(stops, ["interrupt"])
        self.assertEqual(self.screen.events, [])

    def test_restart_keeps_elapsed_wait_for_an_unreadable_screen(self):
        tmp = _paths.tmpdir()
        self.screen = UnknownScreens(recover=False)
        self.interrupt_after_30_seconds(tmp)
        self.escalated(tmp)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.labels, ["needs-coordinator"])
        self.assertEqual(self.screen.waited, 90)

    def test_restart_keeps_elapsed_wait_for_changing_prompts(self):
        tmp = _paths.tmpdir()
        self.screen = StuckScreens(solved=True)
        self.screen.prompts = {"builder": ["git diff", "git status"] * 200}
        self.screen.polls = 1
        self.screen.changed = RUN_SCREEN.format(cmd="git log")
        self.interrupt_after_30_seconds(tmp)
        self.completed(tmp)
        self.assertEqual(self.screen.events, ["lead"])
        self.assertEqual(self.screen.keys, [])
        self.assertEqual(self.screen.launch_wait, 90)
