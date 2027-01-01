import json

from test_lead_auto_roles import AutoCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE


class WriterCase(AutoCase):
    def writers(self, configured, **remaining):
        settings = self.root / "settings"
        (settings / "role_test_writers.json").write_text(
            json.dumps(dict(key="role_test_writers", value=",".join(configured))))
        policy = json.loads((settings / "role_switch.json").read_text())
        policy["value"]["priority"]["test_writers"] = ["codex", "agy", "claude"]
        (settings / "role_switch.json").write_text(json.dumps(policy))
        stats = {name: dict(remaining=value, logged_in=True, approval=True) for name, value in remaining.items()}
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))

        def stage(argv):
            if "-test-writer" in argv[argv.index("--name") + 1]:
                return 0, json.dumps(ok(WROTE)[1])
            raise KeyboardInterrupt

        self.answer = stage
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags=())
        self.assertEqual(self.calls[-1], ("builder", "codex"))
        return [kind for role, kind in self.calls if role.startswith("test-writer")]


class SingleWriterTest(WriterCase):
    def test_single_configured_writer_stays_single(self):
        chosen = self.writers(["claude"], codex=90, agy=70, claude=80)
        self.assertEqual(len(chosen), 1, chosen)
        self.assertNotEqual(chosen, ["codex"])
