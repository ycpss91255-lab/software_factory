import json

from test_lead_local_weekly import LocalCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class WriterFailoverTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.policy(allow_unknown=["agy"])
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"].update(coding=["codex", "agy"], test_writers=["codex", "agy", "claude"])
        settings.write_text(json.dumps(policy))
        self.codex(50)
        self.claude(20)

    def stage(self, argv):
        role, kind = self.calls[-1]
        if not role.startswith("test-writer"):
            raise KeyboardInterrupt
        if kind == "codex":
            return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                      reset_at=self.now + 5 * 86400, screen="You've hit your usage limit."))
        return 0, json.dumps(ok(WROTE)[1])

    def test_writer_quota_stop_continues_with_next_vendor(self):
        self.answer = self.stage
        try:
            self.cli(self.tmp, flags=(), wait_for_quota=True)
        except KeyboardInterrupt:
            pass
        writers = [kind for role, kind in self.calls if role.startswith("test-writer")]
        self.assertEqual(writers, ["codex", "agy", "claude"], self.calls)
        self.assertEqual(self.calls[-1], ("builder", "agy"))
        self.assertNotIn("needs-coordinator", self.screen.labels)
