import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib
import unittest

import test_init_delegated_upgrade as upgrades
from init_helpers import codex_hook_records


class ToolUpgrade(unittest.TestCase):
    def legacy_workspace(self):
        fixture = upgrades.DelegatedUpgrade()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        for name, section in ((".codex", "hooks"), (".agents", "herdr-tracks")):
            path = fixture.root / name / "hooks.json"
            config = json.loads(path.read_text())
            groups = config[section]["PreToolUse"]
            for group in groups:
                group["hooks"] = [h for h in group["hooks"] if "/ws_policy_guard.py" not in h["command"]]
            groups[:] = [group for group in groups if group["hooks"]]
            path.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n")
        state = Path(fixture.home, ".codex/config.toml")
        state.write_text(state.read_text().split("[hooks.state.")[0])
        upgrades.trust_codex_hooks(fixture.home, fixture.ws)
        fixture.grant()
        return fixture

    def test_empty_registry_delegated_upgrade_preserves_hooks_and_trust(self):
        fixture = self.legacy_workspace()
        files = (fixture.root / ".codex/hooks.json", fixture.root / ".agents/hooks.json",
                 Path(fixture.home, ".codex/config.toml"))
        before = {path: path.read_bytes() for path in files}
        output = fixture.cli("--delegated-upgrade")
        self.assertNotRegex(output, r"(?i)Trust all|重新信任")
        self.assertEqual((fixture.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
        for path in files:
            self.assertEqual(path.read_bytes(), before[path], path)

    def test_first_registration_installs_and_trusts_guards(self):
        fixture = self.legacy_workspace()
        (fixture.root / "remote.sh").write_text("echo ok\n")
        fixture.cli("--register-tool", "remote.sh", "--interpreter", "bash", "--role", "lead",
                    terminal=True, agent=False)
        state = tomllib.loads(Path(fixture.home, ".codex/config.toml").read_text())["hooks"]["state"]
        for key, digest in codex_hook_records(fixture.ws).items():
            self.assertEqual(state.get(key, {}).get("trusted_hash"), digest, key)
        for name in (".codex", ".agents"):
            with self.subTest(name=name):
                self.assertIn("/ws_policy_guard.py", (fixture.root / name / "hooks.json").read_text())

    def test_last_removal_restores_hooks(self):
        fixture = upgrades.DelegatedUpgrade()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        files = [fixture.root / folder / "hooks.json" for folder in (".codex", ".agents")]
        before = {path: path.read_bytes() for path in files}
        for name in ("first.sh", "second.sh"):
            (fixture.root / name).write_text("echo ok\n")
            fixture.cli("--register-tool", name, "--interpreter", "bash", "--role", "lead",
                        terminal=True, agent=False)
        fixture.cli("--remove-tool", "first.sh", terminal=True, agent=False)
        for path in files:
            self.assertIn("/ws_policy_guard.py", path.read_text())
        fixture.cli("--remove-tool", "second.sh", terminal=True, agent=False)
        for path in files:
            with self.subTest(platform=path.parent.name):
                self.assertNotIn("/ws_policy_guard.py", path.read_text())
                self.assertEqual(path.read_bytes(), before[path])

    def test_registered_workspace_upgrade_keeps_guards_and_trust(self):
        for args in (("--only", "ws-harness", "--apply", "--yes"), ("--delegated-upgrade",)):
            with self.subTest(args=args):
                fixture = self.legacy_workspace()
                (fixture.root / "remote.sh").write_text("echo ok\n")
                fixture.cli("--register-tool", "remote.sh", "--interpreter", "bash", "--role", "lead",
                            terminal=True, agent=False)
                hooks = [fixture.root / name / "hooks.json" for name in (".codex", ".agents")]
                config = Path(fixture.home, ".codex/config.toml")
                before = {path: path.read_bytes() for path in (*hooks, config)}
                delegated = args == ("--delegated-upgrade",)
                output = fixture.cli(*args, agent=None if delegated else False)
                self.assertNotRegex(output, r"(?i)Trust all|重新信任")
                self.assertEqual((fixture.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
                for path in hooks:
                    self.assertIn("/ws_policy_guard.py", path.read_text())
                for path, data in before.items():
                    self.assertEqual(path.read_bytes(), data, path)
                state = tomllib.loads(config.read_text())["hooks"]["state"]
                for key, digest in codex_hook_records(fixture.ws).items():
                    self.assertEqual(state.get(key, {}).get("trusted_hash"), digest, key)

    def test_upgrade_preserves_registered_tool(self):
        fixture = upgrades.DelegatedUpgrade()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        path = "tools/remote_test.sh"
        (fixture.root / "tools").mkdir()
        (fixture.root / path).write_text("echo ok\n")
        fixture.cli("--register-tool", path, "--interpreter", "bash", "--role", "lead",
                    terminal=True, agent=False)
        self.assertIn(path, fixture.cli("--list-tools", terminal=True, agent=False))
        fixture.cli("--only", "ws-harness", "--apply", "--yes", agent=False)
        self.assertEqual((fixture.root / ".herdr-tracks/app/VERSION").read_text(), "1.1.0\n")
        self.assertIn(path, fixture.cli("--list-tools", terminal=True, agent=False))

    def test_delegated_upgrade_keeps_registered_tool_runnable(self):
        fixture = upgrades.DelegatedUpgrade()
        self.addCleanup(fixture.doCleanups)
        fixture.setUp()
        path = "tools/remote_test.sh"
        (fixture.root / "tools").mkdir()
        (fixture.root / path).write_text("echo ok\n")
        fixture.grant()
        fixture.cli("--register-tool", path, "--interpreter", "bash", "--role", "lead",
                    terminal=True, agent=False)
        fixture.cli("--delegated-upgrade")
        app = fixture.root / ".herdr-tracks/app"
        self.assertEqual((app / "VERSION").read_text(), "1.1.0\n")
        self.assertIn(path, fixture.cli("--list-tools", terminal=True, agent=False))
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=fixture.ws,
                   HERDR_TRACKS_ROLE="lead", HERDR_TRACKS_AGENT_NAME="sf-i1225-lead")
        event = dict(hook_event_name="PreToolUse", cwd=fixture.ws, tool_name="Bash",
                     tool_input=dict(command=f"bash {path} status"))
        result = subprocess.run([sys.executable, "-I", str(app / "hooks/ws_policy_guard.py")],
                                cwd=fixture.ws, env=env, input=json.dumps(event),
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
