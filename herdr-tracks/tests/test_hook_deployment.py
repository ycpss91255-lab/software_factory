import shlex
import unittest
from pathlib import Path

import _paths  # noqa: F401
import ws_harness


class HookDeploymentTest(unittest.TestCase):
    def test_manifest_accounts_for_every_hook(self):
        directory = Path(__file__).resolve().parents[1] / "hooks"
        scripts = {path.name for path in directory.glob("*.py")}
        manifest = getattr(ws_harness, "HOOK_DEPLOYMENTS", {})
        self.assertEqual(scripts, set(manifest))
        for script, targets in manifest.items():
            with self.subTest(script=script):
                if script == "policy_guard.py":
                    self.assertIn("#240", targets)
                elif script == "coordinator_stop.py":
                    self.assertIn(("claude", "Stop"), targets)
                elif isinstance(targets, str):
                    self.assertTrue(targets.strip())
                else:
                    self.assertTrue(targets)
                    for agent, event in targets:
                        self.assertTrue(agent.strip())
                        self.assertTrue(event.strip())

    def test_no_edit_guard_runs_before_bash(self):
        ws = "/w/demo_ws"
        for generate in (ws_harness.claude_settings, ws_harness.codex_hooks):
            with self.subTest(agent=generate.__name__):
                commands = [
                    shlex.split(hook["command"])
                    for entry in generate(ws)["hooks"]["PreToolUse"]
                    if entry.get("matcher") == "Bash"
                    for hook in entry["hooks"]
                    if hook.get("type") == "command"
                ]
                self.assertIn(
                    ["python3", "-I", f"{ws}/.herdr-tracks/app/hooks/no_edit_guard.py"],
                    commands,
                )
