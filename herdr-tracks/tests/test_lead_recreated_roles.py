import _paths
from test_lead_interrupted import InterruptedScreens
from test_lead_restart import ScriptedCase


class RecreatedRolesTest(ScriptedCase):
    def wait(self, seconds):
        if seconds >= 1:
            super().wait(seconds)

    def test_agent_missing_at_restart_gets_its_first_prompt_handled_once(self):
        for role, command, key in (("builder", "git push origin HEAD", "esc"),
                                   ("review-spec", "git status", "y"),
                                   ("review-spec", "git push origin HEAD", "esc")):
            with self.subTest(role=role, command=command):
                tmp = _paths.tmpdir()
                name = f"i7-codex-{role}"
                self.screen = InterruptedScreens(solved=False)
                self.screen.prompts = {role: [command] * 200}
                self.interrupted(tmp)
                self.assertTrue(self.screen.interrupted)
                self.assertEqual(self.screen.keys, [(name, key)])
                self.screen.agents = [a for a in self.screen.agents if a["name"] != name]
                self.screen.prompts = {role: [command]}
                self.completed(tmp)
                self.assertEqual(self.screen.keys, [(name, key)] * 2)
                self.assertEqual(self.screen.waited, 30)
                self.assertEqual(self.screen.events, [])
