import shlex
import unittest

import _paths  # noqa: F401
import ws_harness


class HookDeploymentTest(unittest.TestCase):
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
