import json

from test_lead_role_audit import LogCase


class UnreadTest(LogCase):
    def test_unknown_first_choice_does_not_replace_current(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["acceptance"] = ["codex", "agy", "claude"]
        settings.write_text(json.dumps(policy))
        self.update(None, claude=None)
        self.completed(self.tmp)
        self.assertEqual({kind for role, kind in self.calls if role == "tester"}, {"claude"})
        rows = self.rows("acceptance")
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual((row["old"], row["new"], row["quota"]["codex"]), ("claude", "claude", None))
            self.assertIsNone(row["quota"]["claude"])
            self.assertTrue(row["reason"])
