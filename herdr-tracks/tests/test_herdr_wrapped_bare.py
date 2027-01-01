import json
import os
import subprocess
import sys
import unittest
from pathlib import Path


class HerdrCases(unittest.TestCase):
    def test_wrapped_bare(self):
        hook = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"
        for command, code in (("env -i herdr", 2), ("timeout 10 herdr", 2),
                              ("command herdr", 2), ("env -i herdr --version", 0)):
            with self.subTest(command=command):
                event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                         "tool_input": {"command": command}}
                result = subprocess.run([sys.executable, "-I", str(hook)], env={"PATH": os.defpath},
                                        input=json.dumps(event), text=True, capture_output=True)
                self.assertEqual(result.returncode, code, result.stderr)
