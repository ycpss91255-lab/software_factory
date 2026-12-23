from pathlib import Path

import _paths
from lead_run import UNRECOGNISED_GRACE_S
from test_lead_restart import ScriptedCase, ScriptedScreens


class StuckScreens(ScriptedScreens):
    def __init__(self, solved):
        super().__init__([])
        self.prompts = {"builder": ["git status"] * 400}
        self.solved = solved

    def run(self, argv, **kw):
        if Path(argv[0]).name == "claude":
            self.launch_wait = getattr(self, "waited", 0)
            if self.solved:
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
        self.assertGreaterEqual(self.screen.launch_wait, UNRECOGNISED_GRACE_S)

    def test_unchanged_approval_exhausts_grace_then_escalates_after_one_lead(self):
        self.screen = StuckScreens(solved=False)
        self.escalated(_paths.tmpdir())
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertEqual(self.screen.events, ["lead"])
        self.assertGreaterEqual(self.screen.launch_wait, UNRECOGNISED_GRACE_S)

    def test_brief_repeat_after_approval_needs_no_lead(self):
        self.screen = StuckScreens(solved=False)
        self.screen.prompts = {"builder": ["git status"] * 2}
        self.completed(_paths.tmpdir())
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.keys, [("i7-codex-builder", "y")])
        self.assertGreater(self.screen.waited, 0)
