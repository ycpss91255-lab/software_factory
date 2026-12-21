import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "rm_guard.py"


class RmGuardTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.tree = self.root / "repo"
        subprocess.run(["git", "init", "-q", self.tree], check=True)
        (self.tree / "protected").touch()
        (self.root / "scratch").touch()
        (self.root / "two words").touch()

    def hook(self, command):
        data = {"tool_name": "Bash", "cwd": str(self.root), "tool_input": {"command": command}}
        result = subprocess.run(
            [sys.executable, "-I", HOOK], cwd=self.root, input=json.dumps(data),
            capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def decision(self, command, expected):
        output = self.hook(command)
        self.assertTrue(output, command)
        reply = json.loads(output)["hookSpecificOutput"]
        self.assertEqual(reply["hookEventName"], "PreToolUse")
        self.assertEqual(reply["permissionDecision"], expected)
        return reply

    def test_allow_all_outside(self):
        for command in ("rm scratch", "rm -f -- scratch 'two words'"):
            with self.subTest(command=command):
                self.decision(command, "allow")
