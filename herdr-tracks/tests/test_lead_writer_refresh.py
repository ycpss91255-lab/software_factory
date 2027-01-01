import json

from test_lead_auto_roles import AutoCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class WriterRefreshTest(AutoCase):
    def test_second_writer_drops_below_reserve_after_first_finishes(self):
        self.update(90)
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["test_writers"] = ["codex", "agy", "claude"]
        settings.write_text(json.dumps(policy))

        def stage(argv):
            if not self.calls[-1][0].startswith("test-writer"):
                raise KeyboardInterrupt
            if len(self.calls) == 1:
                quota = self.root / "weekly-quota.json"
                data = json.loads(quota.read_text())
                data["agy"]["remaining"] = 14
                quota.write_text(json.dumps(data))
            return 0, json.dumps(ok(WROTE)[1])

        self.answer = stage
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls[-1], ("builder", "codex"))
        self.assertEqual([kind for role, kind in self.calls[:-1]], ["codex", "claude"])
