import json

from test_lead_pin_release import PinCase


class PinBuilderTest(PinCase):
    def test_manual_builder_kept_until_low(self):
        self.update(90)
        self.order(coding=["codex", "agy"])
        self.command("switch", "--changes", json.dumps(dict(coding="agy")))
        self.assertEqual(self.stop_at("-builder"), ("builder", "agy"))
        stats = json.loads((self.root / "weekly-quota.json").read_text())
        stats["agy"]["remaining"] = 14
        (self.root / "weekly-quota.json").write_text(json.dumps(stats))
        self.assertEqual(self.stop_at("-builder"), ("builder", "codex"))
