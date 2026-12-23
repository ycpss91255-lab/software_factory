import json

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class RecreatedUnknownScreens(ScriptedScreens):
    def __init__(self, role):
        super().__init__([])
        self.name = f"i7-codex-{role}"
        self.waited = 0
        self.reads = 0

    def drive(self, argv):
        if argv[argv.index("--name") + 1] != self.name:
            return super().drive(argv)
        self.reads += 1
        if self.reads > 200:
            raise AssertionError("重建後仍無法辨識，超過寬限仍持續輪詢")
        self.agents = [a for a in self.agents if a["name"] != self.name]
        self.add_agent(self.name, self.add_tab(self.name)[1])
        return 3, json.dumps(dict(status="blocked", reason="unknown", screen="..."))


class RecreatedGraceTest(ScriptedCase):
    def test_unknown_screen_still_reaches_wait_limit_when_agent_is_recreated_each_read(self):
        for role in ("builder", "review-spec"):
            with self.subTest(role=role):
                self.screen = RecreatedUnknownScreens(role)
                rc, result = self.cli(_paths.tmpdir())
                self.assertEqual(self.screen.waited, 90, result)
                self.assertEqual((rc, result["status"]), (2, "blocked"))
                self.assertEqual(self.screen.labels, ["needs-coordinator"])
                self.assertIn(self.screen.name, "\n".join(self.screen.comments))
                self.assertEqual(self.screen.keys, [])
                self.assertEqual(self.screen.events, [])
