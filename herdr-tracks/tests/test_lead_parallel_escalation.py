import _paths
from test_lead_policy_escalation import PolicyScreens
from test_lead_restart import ScriptedCase


class ParallelEscalationTest(ScriptedCase):
    def test_report_lists_every_reviewer_stopped_in_the_same_round(self):
        stopped = {"review-spec": "sudo ls", "review-standards": "sudo pwd"}
        self.screen = PolicyScreens([])
        self.screen.prompts = {role: [command] * 5 for role, command in stopped.items()}
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual((rc, result["status"]), (2, "blocked"))
        self.assertEqual(self.screen.keys, [])
        self.assertNotIn("lead", self.screen.events)
        self.assertEqual(self.screen.labels, ["ready-for-human"])
        report = "\n".join(self.screen.comments)
        for role, command in stopped.items():
            with self.subTest(role=role):
                self.assertIn(f"i7-codex-{role}", report)
                self.assertIn(command, report)
