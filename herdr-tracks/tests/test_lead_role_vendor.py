import json

from test_lead_auto_roles import AutoCase


class VendorTest(AutoCase):
    def test_builder_skips_vendor_needed_by_final_review(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"]["coding"] = ["codex", "claude", "agy"]
        settings.write_text(json.dumps(policy))
        self.completed(self.tmp)
        self.assertEqual({kind for role, kind in self.calls if role == "builder"}, {"agy"})
        self.assertEqual({kind for role, kind in self.calls if role == "review-final"}, {"claude"})
