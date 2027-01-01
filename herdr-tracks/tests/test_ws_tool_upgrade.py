import json
import os
import subprocess
import sys
import unittest

import test_init_delegated_upgrade as upgrades


class ToolUpgrade(unittest.TestCase):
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
