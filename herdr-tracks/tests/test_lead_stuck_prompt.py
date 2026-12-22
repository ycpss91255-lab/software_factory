from pathlib import Path

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class StuckScreens(ScriptedScreens):
    def __init__(self, solved):
        super().__init__([])
        self.prompts = {"builder": ["git status"] * 20}
        self.solved = solved

    def run(self, argv, **kw):
        if Path(argv[0]).name == "claude" and self.solved:
            self.prompts = {}
        return super().run(argv, **kw)


class StuckPromptTest(ScriptedCase):
    def test_prompt_unchanged_after_approval_starts_one_lead_then_continues(self):
        self.screen = StuckScreens(solved=True)
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.events, ["lead"], result)
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
