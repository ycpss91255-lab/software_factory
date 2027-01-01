import hashlib
import json
from pathlib import Path
import re
import shlex
import unittest

import test_init_delegated_upgrade as fixtures


class StandardHooks(unittest.TestCase):
    claude = ".claude/settings.json"

    def setUp(self):
        case = fixtures.DelegatedUpgrade("run")
        self.addCleanup(case.doCleanups)
        case.setUp()
        self.case = case
        self.cli = case.cli
        self.record = case.grant()
        self.settings = case.root / self.claude

    def legacy(self, relative, section, change):
        path = self.case.root / relative
        data = json.loads(path.read_text())
        standard = [f"{event} {group.get('matcher', '*')} {hook['command']}"
                    for event, groups in data[section].items()
                    for group in groups for hook in group["hooks"]]
        data["env"] = {"LOCAL": "one"}
        data[section]["PreToolUse"].append(
            {"matcher": "Local", "hooks": [{"type": "command", "command": "echo local"}]})
        expected = json.loads(json.dumps(data))
        change(data[section])
        path.write_text(json.dumps(data))
        grant = json.loads(self.record.read_text())
        grant.setdefault("accepted", {})[relative] = {
            "hooks": sorted(standard), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        self.record.write_text(json.dumps(grant))
        return expected

    def assert_merged(self, relative, section, expected):
        def parts(data):
            hooks = [(event, group.get("matcher", "*"), json.dumps(hook, sort_keys=True))
                     for event, groups in data[section].items()
                     for group in groups for hook in group["hooks"]]
            return sorted(hooks), {key: value for key, value in data.items() if key != section}

        actual = json.loads((self.case.root / relative).read_text())
        self.assertEqual(parts(actual), parts(expected))

    def missing_stop(self):
        return self.legacy(self.claude, "hooks", lambda events: events.pop("Stop"))

    def test_manifest_only_preserves_local_hook_and_restores_stop(self):
        manifest = self.case.root / ".herdr-tracks/harness.json"
        self.assertIn(self.claude, json.loads(manifest.read_text())["files"])
        self.assertNotIn("accepted", json.loads(self.record.read_text()))
        expected = json.loads(self.settings.read_text())
        expected["hooks"]["PreToolUse"].append(
            {"matcher": "Local", "hooks": [{"type": "command", "command": "echo local"}]})
        data = json.loads(json.dumps(expected))
        del data["hooks"]["Stop"]
        self.settings.write_text(json.dumps(data))
        self.cli("--delegated-upgrade")
        self.assert_merged(self.claude, "hooks", expected)

    def test_manifest_only_merges_codex_and_agy(self):
        manifest = json.loads((self.case.root / ".herdr-tracks/harness.json").read_text())
        self.assertNotIn("accepted", json.loads(self.record.read_text()))
        for relative, section, args, agent in (
                (".agents/hooks.json", "herdr-tracks", ("--delegated-upgrade",), None),
                (".codex/hooks.json", "hooks", ("--only", "ws-harness", "--apply", "--yes"), False)):
            with self.subTest(relative=relative):
                self.assertIn(relative, manifest["files"])
                path = self.case.root / relative
                expected = json.loads(path.read_text())
                expected[section]["PreToolUse"].append(
                    {"matcher": "Local", "hooks": [{"type": "command", "command": "echo local"}]})
                data = json.loads(json.dumps(expected))
                data[section]["PreToolUse"][0]["hooks"].pop()
                path.write_text(json.dumps(data))
                self.cli(*args, agent=agent)
                self.assert_merged(relative, section, expected)

    def test_restore_after_revocation_keeps_delegation_revoked(self):
        self.missing_stop()
        before = self.settings.read_bytes()
        output = self.cli("--delegated-upgrade")
        self.assertNotEqual(self.settings.read_bytes(), before)
        restore = re.search(r"python3 -I [^\n]*--restore-upgrade[^\n]*", output)
        self.assertIsNotNone(restore, output)
        self.cli("--revoke-upgrade", agent=False, terminal=True)
        self.assertFalse(self.record.exists())
        self.cli(command=shlex.split(restore.group()), agent=False, terminal=True)
        self.assertEqual(self.settings.read_bytes(), before)
        self.assertFalse(self.record.exists())
        self.cli("--delegated-upgrade", success=False)

    def test_restore_stop_and_repeat_without_changes(self):
        expected = self.missing_stop()
        self.cli("--delegated-upgrade")
        self.assertEqual(json.loads(self.settings.read_text()), expected)
        paths = (self.settings, self.record)
        before = [path.read_bytes() for path in paths]
        self.cli("--delegated-upgrade")
        self.assertEqual([path.read_bytes() for path in paths], before)

    def test_local_edits_after_acceptance_survive_upgrade(self):
        expected = {}
        for relative, section in ((self.claude, "hooks"), (".codex/hooks.json", "hooks"),
                                  (".agents/hooks.json", "herdr-tracks")):
            data = self.legacy(relative, section, lambda events: None)
            data["env"]["LOCAL"] = "two"
            data[section]["PreToolUse"][-1]["hooks"][0]["command"] = "echo edited"
            data[section]["PreToolUse"][0]["hooks"].append(
                {"type": "command", "command": "echo grouped"})
            path = self.case.root / relative
            path.write_text(json.dumps(data))
            expected[path] = data
        fixtures.trust_codex_hooks(self.case.home, self.case.ws)
        self.cli("--delegated-upgrade")
        for path, data in expected.items():
            self.assertEqual(json.loads(path.read_text()), data)

    def test_upgrade_replaces_retired_standard_and_updates_command(self):
        expected = self.legacy(self.claude, "hooks", lambda events: None)
        module = self.case.app / "shared/ws_harness.py"
        hooks = self.case.app / "hooks"
        old, new = "coordinator_stop.py", "replacement_stop.py"
        (hooks / old).rename(hooks / new)
        module.write_text(module.read_text().replace(old, new).replace(
            '"coordinator_watch.py")}', '"coordinator_watch.py") + " --new"}'))
        self.case.release("1.2.0")
        self.cli("--delegated-upgrade")
        events = expected["hooks"]
        stop = events["Stop"][0]["hooks"][0]
        stop["command"] = stop["command"].replace(old, new)
        events["PreToolUse"][1]["hooks"][0]["command"] += " --new"
        self.assert_merged(self.claude, "hooks", expected)

    def test_agy_receives_new_matcher_and_drops_retired_matcher(self):
        relative, section = ".agents/hooks.json", "herdr-tracks"
        expected = self.legacy(relative, section, lambda events: None)
        module = self.case.app / "shared/ws_harness.py"
        source = module.read_text()
        changed = source.replace('("write_file", "edit_file")', '("write_file", "new_edit_tool")')
        self.assertNotEqual(source, changed)
        module.write_text(changed)
        self.case.release("1.2.0")
        self.cli("--delegated-upgrade")
        for group in expected[section]["PreToolUse"]:
            if group["matcher"] == "edit_file":
                group["matcher"] = "new_edit_tool"
        self.assert_merged(relative, section, expected)

    def test_codex_standard_update_waits_for_trust_and_keeps_local_hooks(self):
        relative = ".codex/hooks.json"
        expected = self.legacy(relative, "hooks", lambda events: None)
        fixtures.trust_codex_hooks(self.case.home, self.case.ws)
        module = self.case.app / "shared/ws_harness.py"
        source = module.read_text()
        changed = source.replace("HOOK_TIMEOUT_S = 30", "HOOK_TIMEOUT_S = 31")
        self.assertNotEqual(source, changed)
        module.write_text(changed)
        self.case.release("1.2.0")
        before = self.case.state()
        output = self.cli("--delegated-upgrade", success=False)
        self.assertRegex(output, r"(?i)trust|信任")
        self.assertEqual(self.case.state(), before)
        self.cli("--only", "ws-harness", "--apply", "--yes", agent=False)
        for group in expected["hooks"]["PreToolUse"]:
            for hook in group["hooks"]:
                if "timeout" in hook:
                    hook["timeout"] = 31
        self.assert_merged(relative, "hooks", expected)
        (Path(self.case.home) / ".codex/config.toml").unlink()
        fixtures.trust_codex_hooks(self.case.home, self.case.ws)
        self.cli("--delegated-upgrade")
        self.assert_merged(relative, "hooks", expected)

    def inspect(self):
        import use_check

        return use_check.check(self.case.ws, config=str(self.case.config))

    def preflight(self):
        result = self.inspect()
        return "\n".join(result["warnings"] + result["problems"] + [result["hint"]])

    def test_missing_standard_reports_item_and_repair_command(self):
        self.missing_stop()
        report = self.preflight()
        self.assertIn("coordinator_stop.py", report)
        self.assertRegex(report, r"init\.py .*--(?:delegated-upgrade|apply)")

    def test_missing_codex_and_agy_standards_are_reported_by_matcher(self):
        codex, agy = ".codex/hooks.json", ".agents/hooks.json"
        edited = {codex: self.legacy(codex, "hooks", lambda events: None),
                  agy: self.legacy(agy, "herdr-tracks", lambda events: None)}
        bash = edited[codex]["hooks"]["PreToolUse"][0]["hooks"]
        bash[:] = [hook for hook in bash if "policy_guard.py" not in hook["command"]]
        groups = edited[agy]["herdr-tracks"]["PreToolUse"]
        groups[:] = [group for group in groups if group["matcher"] != "edit_file"]
        for relative, data in edited.items():
            (self.case.root / relative).write_text(json.dumps(data))
        report = self.preflight()
        for item in ("policy_guard.py", "edit_scope_guard.py", "edit_file"):
            self.assertIn(item, report)
        self.assertNotIn("write_file", report)
        self.assertRegex(report, r"init\.py .*--(?:delegated-upgrade|apply)")

    def test_missing_file_reports_each_enabled_hook_and_repair_command(self):
        for relative, section, disable_stop in (
                (self.claude, "hooks", False),
                (".codex/hooks.json", "hooks", False),
                (".agents/hooks.json", "herdr-tracks", False),
                (self.claude, "hooks", True)):
            with self.subTest(relative=relative, disable_stop=disable_stop):
                path = self.case.root / relative
                original = path.read_bytes()
                events = json.loads(original)[section]
                if disable_stop:
                    self.missing_stop()
                    self.disable("coordinator_stop.py")
                    events.pop("Stop")
                path.unlink()
                try:
                    result = self.inspect()
                finally:
                    path.write_bytes(original)
                messages = result["warnings"] + result["problems"]
                gaps = "\n".join(msg for msg in messages if "disabled" not in msg.lower()
                                 and "停用" not in msg)
                if disable_stop:
                    self.assertNotIn("coordinator_stop.py", gaps)
                    self.assertTrue(any("coordinator_stop.py" in msg and
                                        ("disabled" in msg.lower() or "停用" in msg)
                                        for msg in result["warnings"]), messages)
                for event, groups in events.items():
                    for group in groups:
                        for hook in group["hooks"]:
                            item = f"{event} {group.get('matcher', '*')} {hook['command']}"
                            self.assertIn(item, gaps)
                self.assertRegex(gaps, r"init\.py .*--(?:delegated-upgrade|apply)")

    def disable(self, script):
        grant = json.loads(self.record.read_text())
        entry = grant["accepted"][self.claude]
        entry["disabled"] = [next(name for name in entry["hooks"] if script in name)]
        self.record.write_text(json.dumps(grant))

    def test_named_stop_opt_out_warns_with_impact_every_time(self):
        self.missing_stop()
        self.disable("coordinator_stop.py")
        self.cli("--delegated-upgrade")
        self.assertNotIn("Stop", json.loads(self.settings.read_text())["hooks"])
        for _ in range(2):
            result = self.inspect()
            report = "\n".join(message for message in result["warnings"] + result["problems"]
                               if "coordinator_stop.py" in message)
            self.assertIn("coordinator_stop.py", report)
            self.assertRegex(report, r"(?i)停用|disabled")
            self.assertRegex(report, r"(?i)影響|impact|不再|無法|will not|won't")

    def test_command_guard_cannot_be_disabled_by_name(self):
        expected = self.legacy(self.claude, "hooks", lambda events: None)
        data = json.loads(json.dumps(expected))
        data["hooks"]["PreToolUse"][0]["hooks"].pop(0)
        self.settings.write_text(json.dumps(data))
        self.disable("gh_explicit_account.py")
        self.cli("--delegated-upgrade")
        self.assert_merged(self.claude, "hooks", expected)
