import dataclasses
import json
import os
import unittest
from unittest import mock

from init_helpers import WsCase, init

import ws_harness

NAME = "ws-harness"
OLD = "# old AGENTS.md from a previous skill version\n"
MANIFEST = os.path.join(".herdr-tracks", "harness.json")


def row(plan):
    return [i for i in plan["items"] if i["name"] == NAME][0]


class HarnessUpgradeTest(WsCase):
    def setUp(self):
        super().setUp()
        self.agents = os.path.join(self.ws, "AGENTS.md")
        self.item = dataclasses.replace(next(i for i in init.items() if i.name == NAME))
        old = os.path.join(self.tmp, "old_agents.md")
        with open(old, "w", encoding="utf-8") as f:
            f.write(OLD)
        with mock.patch.object(ws_harness, "AGENTS_TEMPLATE", old):
            plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(self.read(self.agents), OLD)
        self.item.version += 1

    def go(self, **kw):
        return init.run(self.ws, home=self.home, registry=[self.item], **kw)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def new_agents(self):
        return self.read(ws_harness.AGENTS_TEMPLATE)

    def test_changed_agents_requires_version_bump(self):
        self.item.version -= 1
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual((init.exit_code(plan), self.read(self.agents) == OLD), (1, True))
        self.item.version += 1
        self.assertEqual(init.exit_code(self.go(dry_run=False, consent=True)), 0)
        self.assertEqual(self.read(self.agents), self.new_agents())

    def test_marker_without_fingerprint_requires_version_bump(self):
        path = init.marker_path(self.ws)
        marker = json.loads(self.read(path))
        marker["items"][NAME].pop("fingerprint", None)
        with open(path, "w", encoding="utf-8") as f:
            json.dump(marker, f)
        self.item.version -= 1
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual((init.exit_code(plan), self.read(self.agents) == OLD), (1, True))
        self.item.version += 1
        self.assertEqual(init.exit_code(self.go(dry_run=False, consent=True)), 0)
        self.assertEqual(self.read(self.agents), self.new_agents())

    def test_unmodified_old_file_is_listed_as_an_update_and_written_after_consent(self):
        plan = self.go()
        self.assertEqual(row(plan)["state"], "missing")
        self.assertIn("AGENTS.md", row(plan)["detail"])
        self.assertEqual(self.read(self.agents), OLD)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual((row(plan)["state"], row(plan)["action"]), ("done", "applied"))
        self.assertEqual(self.read(self.agents), self.new_agents())

    def test_updated_file_can_be_updated_again_on_the_next_upgrade(self):
        self.go(dry_run=False, consent=True)
        newer = os.path.join(self.tmp, "newer_agents.md")
        with open(newer, "w", encoding="utf-8") as f:
            f.write("# newer\n")
        with mock.patch.object(ws_harness, "AGENTS_TEMPLATE", newer):
            self.item.version += 1
            plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(self.read(self.agents), "# newer\n")

    def test_user_modified_file_stays_a_conflict_with_a_diff_and_is_not_overwritten(self):
        with open(self.agents, "a", encoding="utf-8") as f:
            f.write("my own rule\n")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertIn("AGENTS.md", row(plan)["detail"])
        self.assertIn("my own rule", row(plan)["diff"])
        self.assertEqual(self.read(self.agents), OLD + "my own rule\n")

    def test_missing_hash_record_is_a_conflict(self):
        path = os.path.join(self.ws, MANIFEST)
        if os.path.exists(path):
            os.remove(path)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertEqual(self.read(self.agents), OLD)

    def test_hash_record_without_this_file_is_a_conflict(self):
        with open(os.path.join(self.ws, MANIFEST), "w", encoding="utf-8") as f:
            json.dump({"files": {}}, f)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertEqual(self.read(self.agents), OLD)

    def test_damaged_hash_record_is_a_conflict(self):
        with open(os.path.join(self.ws, MANIFEST), "w", encoding="utf-8") as f:
            f.write("{not json")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertEqual(self.read(self.agents), OLD)

    def test_deleted_file_is_written_again(self):
        os.remove(self.agents)
        self.assertEqual(row(self.go())["state"], "missing")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(self.read(self.agents), self.new_agents())

    def test_changed_permission_bits_are_a_conflict(self):
        os.chmod(self.agents, os.stat(self.agents).st_mode ^ 0o040)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertEqual(self.read(self.agents), OLD)


if __name__ == "__main__":
    unittest.main()
