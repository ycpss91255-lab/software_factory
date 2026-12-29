import _paths
from test_lead_restart import ScriptedCase
from test_lead_stuck_prompt import StuckScreens
from test_tester_approvals import RUN_SCREEN


class ReviewerTimeoutTest(ScriptedCase):
    def test_stuck_reviewer_prompt_starts_one_lead_after_grace_then_escalates(self):
        for case, commands, keys in (("approved", ["git status"], ["y"]),
                                     ("denied", ["git push origin HEAD"], ["esc"]),
                                     ("replaced", ["git diff", "git status"], [])):
            with self.subTest(case=case):
                self.screen = StuckScreens(solved=False)
                self.screen.prompts = {"review-spec": commands * (400 // len(commands))}
                if case == "replaced":
                    self.screen.changed = RUN_SCREEN.format(cmd="git log")
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.events, ["lead"], result)
                self.assertGreaterEqual(self.screen.launch_wait, 90)
                self.assertEqual(rc, 2, result)
                self.assertFalse(self.screen.reviewed)
                self.assertEqual(self.screen.labels, ["needs-coordinator"])
                self.assertEqual(self.screen.keys, [("i7-codex-review-spec", key) for key in keys])
                self.assertLess(self.screen.polls, 500)
