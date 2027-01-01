import json

from test_lead_auto_roles import AutoCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class WriterReturnTest(AutoCase):
    def test_second_writer_returns_to_first_choice_after_reset(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["test_writers"] = ["codex", "agy", "claude"]
        settings.write_text(json.dumps(policy))

        def stage(argv):
            if not self.calls[-1][0].startswith("test-writer"):
                raise KeyboardInterrupt
            self.update(95)
            return 0, json.dumps(ok(WROTE)[1])

        self.answer = stage
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls[-1], ("builder", "codex"))
        self.assertEqual([kind for role, kind in self.calls[:-1]], ["agy", "codex"])
