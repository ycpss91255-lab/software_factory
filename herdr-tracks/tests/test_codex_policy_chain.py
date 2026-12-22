import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


class CodexPolicyChainTest(unittest.TestCase):
    def test_forbidden_edit_chained_after_allowed_view_is_denied(self):
        hook = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
        prefix = "GH_TOKEN=$(gh auth token --user example-agent) gh issue "
        for joiner in (" && ", "; ", " || "):
            command = prefix + "view 790" + joiner + prefix + "edit 790 --title changed"
            with self.subTest(command=command):
                payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "tool_input": {"command": command}}
                result = subprocess.run(
                    [sys.executable, "-I", str(hook)], input=json.dumps(payload),
                    env=dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="reviewer"),
                    text=True, capture_output=True,
                )
                self.assertEqual(result.returncode, 2, result.stderr)
