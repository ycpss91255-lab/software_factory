import _paths
from test_lead_interrupted import InterruptedScreens
from test_lead_restart import ScriptedCase


class RecreatedAgentTest(ScriptedCase):
    def wait(self, seconds):
        if seconds >= 1:
            super().wait(seconds)

    def test_recreated_builder_handles_same_prompt_immediately(self):
        tmp = _paths.tmpdir()
        self.screen = InterruptedScreens(solved=False)
        self.interrupted(tmp)
        name = "i7-codex-builder"
        self.assertEqual(self.screen.keys, [(name, "y")])
        self.assertEqual(self.screen.waited, 30)
        old = next(a for a in self.screen.agents if a["name"] == name)
        self.screen.agents.remove(old)
        self.screen.add_agent(name, self.screen.add_tab(name)[1])
        self.screen.prompts = {"builder": ["git status"]}
        self.completed(tmp)
        self.assertEqual(self.screen.keys, [(name, "y")] * 2)
        self.assertEqual(self.screen.waited, 30)
        self.assertEqual(self.screen.events, [])
