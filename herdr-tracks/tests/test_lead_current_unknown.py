import json

from test_lead_role_audit import LogCase


class CurrentUnknownTest(LogCase):
    def test_keep_unknown_incumbent_before_known_first_choice(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(acceptance=["codex", "claude"])
        settings.write_text(json.dumps(policy))
        self.update(95, claude=None)
        self.completed(self.tmp)
        self.assertEqual({k for r, k in self.calls if r == "tester"}, {"claude"})
        row = self.rows("acceptance")[0]
        self.assertEqual((row["old"], row["new"]), ("claude", "claude"))
        self.assertIsNone(row["quota"]["claude"])
        self.assertTrue(row["reason"])
