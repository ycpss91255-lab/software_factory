import json

import _paths
from test_lead_interrupted import InterruptedScreens
from test_lead_restart import ScriptedCase


class ReleasedScreens(InterruptedScreens):
    def __init__(self, role, command):
        super().__init__(solved=False)
        self.role = role
        self.prompts = {role: [command] * 200}
        self.after = [command, "working", command]

    def drive(self, argv):
        if self.interrupted and argv[argv.index("--name") + 1].endswith("-" + self.role):
            step = self.after.pop(0) if self.after else None
            if step == "working":
                return 5, json.dumps(dict(status="running", agent_status="working"))
            self.prompts = {self.role: [step] if step else []}
        return super().drive(argv)


class RestartReleaseTest(ScriptedCase):
    def test_restart_resends_only_after_the_prompt_was_released(self):
        for role in ("builder", "review-spec"):
            for command, key in (("git status", "y"), ("git push origin HEAD", "esc")):
                with self.subTest(role=role, command=command):
                    tmp = _paths.tmpdir()
                    self.screen = ReleasedScreens(role, command)
                    self.interrupted(tmp)
                    self.assertTrue(self.screen.interrupted)
                    self.assertEqual(self.screen.keys, [(f"i7-codex-{role}", key)])
                    self.completed(tmp)
                    self.assertEqual(self.screen.after, [])
                    self.assertEqual(self.screen.events, [])
                    self.assertEqual(self.screen.keys, [(f"i7-codex-{role}", key)] * 2)
