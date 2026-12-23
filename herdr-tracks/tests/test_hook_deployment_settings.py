import os
import shlex
import unittest

import _paths  # noqa: F401
import ws_harness


class HookDeploymentSettingsTest(unittest.TestCase):
    def test_manifest_targets_match_generated_settings(self):
        ws = "/w/demo_ws"
        hooks_dir = f"{ws}/.herdr-tracks/app/hooks"
        manifest = getattr(ws_harness, "HOOK_DEPLOYMENTS", {})
        for agent, generate in (("claude", ws_harness.claude_settings), ("codex", ws_harness.codex_hooks)):
            with self.subTest(agent=agent):
                declared = {
                    (script, event)
                    for script, targets in manifest.items()
                    if not isinstance(targets, str)
                    for name, event in targets
                    if name == agent
                }
                generated = {
                    (os.path.basename(arg), event)
                    for event, entries in generate(ws)["hooks"].items()
                    for entry in entries
                    for hook in entry["hooks"]
                    for arg in shlex.split(hook["command"])
                    if os.path.dirname(arg) == hooks_dir
                }
                self.assertEqual(generated, declared)
