import _paths
from test_lead_policy_escalation import PolicyScreens
from test_lead_restart import ScriptedCase


class ReviewerEscalationTest(ScriptedCase):
    def test_reviewer_major_command_is_left_to_a_human_with_comment_before_label(self):
        self.screen = PolicyScreens([])
        self.screen.prompts = {"review-spec": ["sudo ls"] * 5}
        rc, result = self.cli(_paths.tmpdir())
        self.assertIn(rc, (2, 3), result)
        self.assertFalse(self.screen.reviewed)
        self.assertEqual(self.screen.keys, [])
        self.assertNotIn("lead", self.screen.events)
        comment, label = self.screen.events[-2:]
        self.assertEqual((comment[0], label), ("comment", "label"))
        self.assertRegex(comment[1], "review")
        self.assertIn("sudo ls", comment[1])
        self.assertEqual(self.screen.labels, ["ready-for-human"])
