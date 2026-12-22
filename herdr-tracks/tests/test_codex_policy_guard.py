import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CodexPolicyTest(unittest.TestCase):
    def test_policy_distinguishes_view_from_forbidden_edit(self):
        hook = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
        prefix = "GH_TOKEN=$(gh auth token --user example-agent) gh issue "
        edit = prefix + "edit 790 --title changed"
        for command, expected in ((prefix + "view 790", 0), (edit, 2), (f"sh -c '{edit}'", 2)):
            with self.subTest(command=command):
                payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "tool_input": {"command": command}}
                result = subprocess.run(
                    [sys.executable, "-I", str(hook)], input=json.dumps(payload),
                    env=dict(os.environ, HERDR_TRACKS_AGENT="1"), text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected == 0 and result.stdout.strip():
                    decision = json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]
                    self.assertEqual(decision, "allow")
