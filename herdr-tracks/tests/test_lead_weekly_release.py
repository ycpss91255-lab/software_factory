import json
import os

from test_lead_local_weekly import LocalCase


class ReleaseCase(LocalCase):
    def limit(self, kind, age):
        path = self.box / f"quota-{kind}.json"
        path.write_text(json.dumps(dict(kind=kind, reset_at=None)))
        os.utime(path, (self.now - age,) * 2)

    def coding(self, *kinds):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=kinds)
        settings.write_text(json.dumps(policy))


class WeeklyReleaseTest(ReleaseCase):
    def test_new_positive_sample_restores_preferred_builder(self):
        self.policy(allow_unknown=["agy"])
        self.coding("codex", "agy")
        self.limit("codex", 300)
        self.codex(20, age=60)
        self.claude(10)
        self.cli(self.tmp)
        self.assertEqual(self.calls[:1], [("builder", "codex")])

    def test_elapsed_reset_after_exhaustion_restores_reviewer(self):
        self.codex(99)
        self.claude(100, reset=-60, age=600)
        self.limit("claude", 300)
        self.cli(self.tmp)
        self.assertEqual(set(self.reviewers()), {"claude"})

    def test_reset_before_exhaustion_keeps_reviewer_blocked(self):
        self.codex(99)
        self.claude(100, reset=-400, age=600)
        self.limit("claude", 300)
        self.cli(self.tmp)
        self.assertEqual(self.reviewers(), [])
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)
