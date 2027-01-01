import json

from test_lead_auto_roles import AutoCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class WriterCountTest(AutoCase):
    def test_three_candidates_for_two_writers(self):
        self.update(90)
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["test_writers"] = ["codex", "agy", "claude"]
        settings.write_text(json.dumps(policy))

        def stage(argv):
            if "-test-writer" in argv[argv.index("--name") + 1]:
                return 0, json.dumps(ok(WROTE)[1])
            raise KeyboardInterrupt

        self.answer = stage
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual([k for r, k in self.calls if r.startswith("test-writer")], ["codex", "agy"])
