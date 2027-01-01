import dataclasses
import json
import os
import shutil
import subprocess
import sys
import unittest
from pathlib import Path

from init_helpers import WsCase, init

ROOT = Path(__file__).resolve().parents[2]
TEMPLATE = Path("skills/tdd-workflow-init/templates/ws/AGENTS.md")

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
        self.release = Path(self.tmp) / "release"
        for folder in ("herdr-tracks", "skills", "worktree-tools/scripts"):
            shutil.copytree(ROOT / folder, self.release / folder,
                            ignore=shutil.ignore_patterns("tests", "__pycache__"))
        plan = self.install_release(OLD)
        self.assertEqual(row(plan)["state"], "done")
        self.assertEqual(self.read(self.agents), OLD)
        self.item.version += 1

    def install_release(self, text):
        (self.release / TEMPLATE).write_text(text, encoding="utf-8")
        result = subprocess.run(
            [sys.executable, "-I", self.release / "herdr-tracks/init/init.py",
             "--ws", self.ws, "--home", self.home, "--only", NAME, "--apply", "--yes", "--json"],
            capture_output=True, text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)
        return json.loads(result.stdout)

    def go(self, **kw):
        return init.run(self.ws, home=self.home, registry=[self.item], **kw)

    def read(self, path):
        with open(path, encoding="utf-8") as f:
            return f.read()

    def new_agents(self):
        return self.read(ROOT / TEMPLATE)

    def test_same_version_upgrades_changed_agents(self):
        path = Path(init.marker_path(self.ws))
        for fingerprint in ("a" * 64, None):
            with self.subTest(fingerprint=fingerprint):
                marker = json.loads(path.read_text())
                item = marker["items"][NAME]
                if fingerprint:
                    item["fingerprint"] = fingerprint
                else:
                    item.pop("fingerprint", None)
                path.write_text(json.dumps(marker))
                content = self.new_agents() if fingerprint else OLD + "\n"
                result = row(self.install_release(content))
                self.assertEqual(result["state"], "done")
                self.assertEqual(result["version"], item["version"])
                self.assertEqual(self.read(self.agents), content)
                saved = json.loads(path.read_text())["items"][NAME]
                self.assertEqual(saved["version"], 1)
                if fingerprint:
                    self.assertNotEqual(saved.get("fingerprint"), fingerprint)

    def test_same_content_from_another_clone_needs_no_version_bump(self):
        self.release = Path(shutil.copytree(self.release, Path(self.tmp) / "other"))
        plan = self.install_release(OLD)
        self.assertEqual(row(plan)["state"], "done")
        source = json.loads(self.read(os.path.join(self.ws, ".herdr-tracks/app/source.json")))
        self.assertTrue(os.path.samefile(source["herdr_tracks"], self.release / "herdr-tracks"))

    def assert_reinstalled_hooks(self, previous):
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        for rel in (".claude/settings.json", ".codex/hooks.json", ".agents/hooks.json"):
            with self.subTest(settings=rel):
                settings = json.loads(self.read(Path(self.ws) / rel))
                events = settings["herdr-tracks" if rel.startswith(".agents/") else "hooks"]
                commands = [hook["command"] for groups in events.values()
                            for group in groups for hook in group["hooks"]]
                self.assertTrue(commands)
                for command in commands:
                    self.assertIn(os.path.join(self.ws, ".herdr-tracks", "app", "hooks", ""), command)
                    self.assertNotIn(os.path.join(previous, ""), command)

    def test_same_release_after_workspace_rename(self):
        previous = self.ws
        self.ws = os.path.join(self.tmp, "renamed_ws")
        os.rename(previous, self.ws)
        self.assert_reinstalled_hooks(previous)

    def test_same_release_after_rename_without_marker_fingerprint(self):
        path = init.marker_path(self.ws)
        marker = json.loads(self.read(path))
        marker["items"][NAME].pop("fingerprint", None)
        self.assertNotIn("fingerprint", marker["items"][NAME])
        with open(path, "w", encoding="utf-8") as f:
            json.dump(marker, f)
        previous = self.ws
        self.ws = os.path.join(self.tmp, "renamed_ws")
        os.rename(previous, self.ws)
        self.assert_reinstalled_hooks(previous)

    def test_first_install_through_workspace_link_in_home(self):
        physical = Path(self.tmp, "physical_ws")
        physical.mkdir()
        alias = Path(self.home, "alias_ws")
        alias.symlink_to(physical, target_is_directory=True)
        self.ws = str(alias)
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        self.assertTrue((physical / ".claude/skills").is_symlink())

    def test_first_install_through_workspace_link_under_project_skills(self):
        physical = Path(self.tmp, "physical_ws")
        physical.mkdir()
        alias = Path(self.home, "projects", "skills", "alias_ws")
        alias.parent.mkdir(parents=True)
        alias.symlink_to(physical, target_is_directory=True)
        self.ws = str(alias)
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        self.assertTrue((physical / ".claude/skills").is_symlink())

    def test_first_install_under_linked_home(self):
        alias = Path(self.tmp, "linked_home")
        alias.symlink_to(self.home, target_is_directory=True)
        self.home = str(alias)
        workspace = alias / "new_ws"
        workspace.mkdir()
        self.ws = str(workspace)
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        self.assertTrue((workspace / ".claude/skills").is_symlink())

    def test_upgrade_removes_obsolete_hook_through_workspace_link_in_home(self):
        obsolete = Path(self.ws, ".herdr-tracks/app/hooks/obsolete.py")
        obsolete.write_text("pass\n", encoding="utf-8")
        alias = Path(self.home, "alias_ws")
        alias.symlink_to(self.ws, target_is_directory=True)
        self.ws = str(alias)
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        self.assertFalse(obsolete.exists())

    def test_same_release_from_symlink_then_physical_workspace(self):
        physical = Path(self.tmp) / "physical_ws"
        physical.mkdir()
        alias = Path(self.tmp) / "alias_ws"
        alias.symlink_to(physical, target_is_directory=True)
        self.ws = str(alias)
        self.assertEqual(row(self.install_release(OLD))["state"], "done")
        self.ws = str(physical)
        self.assert_reinstalled_hooks(alias)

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
        contract = self.release / "herdr-tracks/shared/init_contract.py"
        with contract.open("a", encoding="utf-8") as stream:
            stream.write(f"\nREQUIRED_ITEMS[{NAME!r}] += 2\n")
        plan = self.install_release("# newer\n")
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
