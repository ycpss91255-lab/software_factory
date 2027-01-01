import json

from test_lead_auto_roles import AutoCase
import test_lead_run as tlr
from test_red_by_tester_chain import WROTE


class WritersTest(AutoCase):
    def test_writers_avoid_low_quota_and_differ_from_builder(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["test_writers"] = ["codex", "agy", "claude"]
        settings.write_text(json.dumps(policy))

        def stage(argv):
            if "-test-writer" in argv[argv.index("--name") + 1]:
                return 0, json.dumps(tlr.ok(WROTE)[1])
            raise KeyboardInterrupt

        self.answer = stage
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        writers = {kind for role, kind in self.calls if role.startswith("test-writer")}
        builders = {kind for role, kind in self.calls if role == "builder"}
        self.assertTrue(writers, self.calls)
        self.assertNotIn("codex", writers)
        self.assertEqual(builders, {"agy"})
        self.assertTrue(writers - builders, self.calls)
