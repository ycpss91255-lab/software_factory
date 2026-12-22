import os
import shlex
import unittest

import _paths  # noqa: F401
import ws_harness


class HookDeploymentAgentsTest(unittest.TestCase):
    def test_manifest_names_only_supported_agents(self):
        for script, targets in ws_harness.HOOK_DEPLOYMENTS.items():
            if isinstance(targets, str):
                continue
            with self.subTest(script=script):
                self.assertLessEqual({agent for agent, _ in targets}, {"claude", "codex", "agy"})

    def test_manifest_targets_match_generated_agy_hooks(self):
        ws = "/w/demo_ws"
        hooks_dir = f"{ws}/.herdr-tracks/app/hooks"
        declared = {
            (script, event)
            for script, targets in ws_harness.HOOK_DEPLOYMENTS.items()
            if not isinstance(targets, str)
            for agent, event in targets
            if agent == "agy"
        }
        generated = {
            (os.path.basename(arg), event)
            for events in ws_harness.agy_hooks(ws).values()
            for event, entries in events.items()
            for entry in entries
            for hook in entry["hooks"]
            for arg in shlex.split(hook["command"])
            if os.path.dirname(arg) == hooks_dir
        }
        self.assertEqual(generated, declared)
