import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens
from test_tester_approvals import RUN_SCREEN


class ReplacementScreens(ScriptedScreens):
    def __init__(self, replacement):
        super().__init__([])
        self.prompts = {"builder": ["git diff", replacement]}
        self.replacement = replacement

    def drive(self, argv):
        result = super().drive(argv)
        if self.polls == 1:
            name = argv[argv.index("--name") + 1]
            agent = next(a for a in self.agents if a["name"] == name)
            agent["screen"] = RUN_SCREEN.format(cmd=self.replacement)
        return result


class ReplacementTest(ScriptedCase):
    def test_changed_prompt_rechecked_against_policy(self):
        for command, key in (("git push origin HEAD", "esc"), ("git status", "y")):
            with self.subTest(command=command):
                self.screen = ReplacementScreens(command)
                self.completed(_paths.tmpdir())
                self.assertEqual(self.screen.keys, [("i7-codex-builder", key)])
                self.assertEqual(self.screen.events, [])
                self.assertGreater(self.screen.waited, 0)
