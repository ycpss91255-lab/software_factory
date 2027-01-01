import json
import unittest

import test_init_delegated_upgrade as fixtures


class AcceptedDifferences(unittest.TestCase):
    relative = ".claude/settings.json"

    def setUp(self):
        case = fixtures.DelegatedUpgrade("run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.cli = case.cli
        self.settings = case.root / self.relative
        self.version = case.root / ".herdr-tracks/app/VERSION"

    def remove_event(self, event):
        data = json.loads(self.settings.read_text())
        data["hooks"].pop(event)
        self.settings.write_text(json.dumps(data))
        return self.settings.read_bytes()

    def customize(self):
        data = json.loads(self.settings.read_text())
        data["env"] = {"LOCAL": "one"}
        self.settings.write_text(json.dumps(data))
        return data

    def test_combined_consent_keeps_settings_and_installs_other_files(self):
        self.case.complete_settings()
        original = self.customize()
        args = ("--apply", "--grant-upgrade")
        before = self.case.state()
        preview = self.cli(*args, agent=False, terminal=True, answers="no\n", success=False)
        self.assertEqual(self.case.state(), before)
        self.assertIn(self.relative, preview)
        self.assertIn("LOCAL", preview)
        result = self.cli(*args, agent=False, terminal=True)
        self.assertIn(self.relative, result)
        self.assertEqual(json.loads(self.settings.read_text()), original)
        self.assertEqual(self.version.read_text().strip(), "1.1.0")
        self.case.release("1.2.0")
        self.cli("--delegated-upgrade")
        self.assertEqual(json.loads(self.settings.read_text()), original)
        self.assertEqual(self.version.read_text().strip(), "1.2.0")

    def test_separate_grant_previews_difference_before_consent(self):
        self.remove_event("Stop")
        before = self.case.state()
        preview = self.cli("--grant-upgrade", agent=False, terminal=True, answers="no\n", success=False)
        self.assertEqual(self.case.state(), before)
        self.assertIn(self.relative, preview)
        self.assertIn("coordinator_stop.py", preview)

    def test_delegated_upgrade_skips_only_consented_bytes(self):
        self.cli("--grant-upgrade", agent=False, terminal=True)
        self.relative = "AGENTS.md"
        self.settings = self.case.root / self.relative
        original = self.settings.read_bytes() + b"\nlocal rule\n"
        self.settings.write_bytes(original)

        def assert_blocked():
            before = self.case.state()
            output = self.cli("--delegated-upgrade", success=False)
            self.assertIn(self.relative, output)
            self.assertEqual(self.case.state(), before)

        def reject_automatic_consent():
            before = self.case.state()
            for agent, terminal in ((True, True), (False, False)):
                self.cli("--grant-upgrade", agent=agent, terminal=terminal, success=False)
                self.assertEqual(self.case.state(), before)
            assert_blocked()

        reject_automatic_consent()
        self.cli("--grant-upgrade", agent=False, terminal=True)
        output = self.cli("--delegated-upgrade")
        self.assertIn(self.relative, output)
        self.assertEqual(self.settings.read_bytes(), original)
        self.assertEqual(self.version.read_text().strip(), "1.1.0")
        log = self.case.root / ".herdr-tracks/upgrades.jsonl"
        event = json.loads(log.read_text().splitlines()[-1])
        self.assertIn(self.relative, json.dumps(event))
        self.assertNotIn(self.relative, event["files"])
        self.case.release("1.2.0")
        self.settings.write_bytes(original + b"\n")
        reject_automatic_consent()
        self.settings.write_bytes(original)
        self.cli("--delegated-upgrade")
        self.assertEqual(self.version.read_text().strip(), "1.2.0")
        self.assertEqual(self.settings.read_bytes(), original)

    def test_accepted_guide_and_settings_are_both_preserved(self):
        settings = self.customize()
        guide = self.case.root / "AGENTS.md"
        guide.write_text(guide.read_text() + "\nlocal rule\n")
        original = guide.read_bytes()
        self.cli("--grant-upgrade", agent=False, terminal=True)
        output = self.cli("--delegated-upgrade")
        self.assertIn("AGENTS.md", output)
        self.assertIn(self.relative, output)
        self.assertEqual(guide.read_bytes(), original)
        self.assertEqual(json.loads(self.settings.read_text()), settings)
        self.assertEqual(self.version.read_text().strip(), "1.1.0")

    def test_missing_pre_tool_use_cannot_be_accepted(self):
        self.remove_event("PreToolUse")
        before = self.case.state()
        output = self.cli("--grant-upgrade", agent=False, terminal=True, success=False)
        self.assertIn(self.relative, output)
        self.assertEqual(self.case.state(), before)

    def test_removed_command_guard_cannot_be_accepted_in_any_hook_file(self):
        for relative, section in ((self.relative, "hooks"), (".codex/hooks.json", "hooks"),
                                  (".agents/hooks.json", "herdr-tracks")):
            with self.subTest(relative=relative):
                path = self.case.root / relative
                original = path.read_bytes()
                data = json.loads(original)
                data[section]["PreToolUse"].pop(0)
                path.write_text(json.dumps(data))
                before = self.case.state()
                output = self.cli("--grant-upgrade", agent=False, terminal=True, success=False)
                self.assertIn(relative, output)
                self.assertEqual(self.case.state(), before)
                path.write_bytes(original)

    def test_combined_consent_refuses_missing_pre_tool_use(self):
        self.case.complete_settings()
        self.remove_event("PreToolUse")
        before = self.case.state()
        output = self.cli("--apply", "--grant-upgrade", agent=False, terminal=True, success=False)
        self.assertIn(self.relative, output)
        self.assertEqual(self.case.state(), before)

    def test_regular_install_stops_when_accepted_file_changes_again(self):
        self.relative = "AGENTS.md"
        self.settings = self.case.root / self.relative
        self.settings.write_bytes(self.settings.read_bytes() + b"\nlocal rule\n")
        changed = self.settings.read_bytes() + b"\n"
        self.cli("--grant-upgrade", agent=False, terminal=True)
        self.settings.write_bytes(changed)
        output = self.cli("--only", "ws-harness", "--apply", "--yes", agent=False, success=False)
        self.assertIn(self.relative, output)
        self.assertEqual(self.settings.read_bytes(), changed)
        self.assertEqual(self.version.read_text().strip(), "1.0.0")

    def test_regular_install_preserves_accepted_file(self):
        original = self.customize()
        self.cli("--grant-upgrade", agent=False, terminal=True)
        output = self.cli("--only", "ws-harness", "--apply", "--yes", agent=False)
        self.assertIn(self.relative, output)
        self.assertEqual(json.loads(self.settings.read_text()), original)
        self.assertEqual(self.version.read_text().strip(), "1.1.0")
