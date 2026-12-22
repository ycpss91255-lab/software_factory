import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class PromptQuietTest(ScriptedCase):
    def test_prompts_settled_by_policy_never_start_a_lead(self):
        for role in ("builder", "review-spec"):
            for first, key in (("git diff", "y"), ("git push origin HEAD", "esc")):
                with self.subTest(role=role, first=first):
                    self.screen = ScriptedScreens([])
                    self.screen.prompts = {role: [first, "git status"]}
                    self.completed(_paths.tmpdir())
                    self.assertEqual(self.screen.keys, [(f"i7-codex-{role}", key), (f"i7-codex-{role}", "y")])
                    self.assertEqual(self.screen.events, [])
