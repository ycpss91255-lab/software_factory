import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class PolicyScreens(ScriptedScreens):
    def run(self, argv, **kw):
        if argv[1:3] == ["issue", "comment"]:
            self.events.append(("comment", kw["input"]))
        if argv[1:3] == ["issue", "edit"] and "--add-label" in argv:
            self.events.append("label")
        return super().run(argv, **kw)


class PolicyEscalationTest(ScriptedCase):
    def test_escalate_redacted_command_before_label_without_approval(self):
        self.screen = PolicyScreens([])
        secret = "ghp_" + "x" * 32
        self.screen.prompts = {"builder": ["sudo ls " + secret]}
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.keys, [])
        self.assertNotIn("lead", self.screen.events)
        comment, label = self.screen.events[-2:]
        self.assertEqual((comment[0], label), ("comment", "label"))
        self.assertIn("builder", comment[1])
        self.assertIn("sudo ls", comment[1])
        self.assertIn("<REDACTED>", comment[1])
        self.assertNotIn(secret, str(self.screen.events))
        self.assertRegex(comment[1], "系統權限|提升權限|系統管理|特權")
