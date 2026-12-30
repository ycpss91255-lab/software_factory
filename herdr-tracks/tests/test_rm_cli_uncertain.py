import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401
import ws_harness


class RmCliUncertainTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        (self.root / "outside").touch()
        (self.root / "loop").symlink_to("loop")
        app = self.root / ".herdr-tracks" / "app"
        app.parent.mkdir()
        app.symlink_to(Path(__file__).resolve().parents[1], target_is_directory=True)
        entry = app / "hooks" / "gh_explicit_account.py"
        self.claude = [sys.executable, "-I", str(entry)]
        self.codex, = (
            shlex.split(hook["command"])
            for group in ws_harness.codex_hooks(str(self.root))["hooks"]["PreToolUse"]
            if group["matcher"] == "Bash"
            for hook in group["hooks"] if str(entry) in hook["command"]
        )

    def invoke(self, argv, command):
        data = {"tool_name": "Bash", "cwd": str(self.root), "tool_input": {"command": command}}
        return subprocess.run(argv, cwd=self.root, input=json.dumps(data),
                              capture_output=True, text=True, timeout=10)

    def test_only_codex_blocks_outside_target_mixed_with_unresolvable_one(self):
        for command in ("rm loop/file", "rm outside loop/file"):
            with self.subTest(agent="claude", command=command):
                result = self.invoke(self.claude, command)
                self.assertEqual((result.returncode, result.stdout), (0, ""), result.stderr)
        with self.subTest(agent="codex"):
            result = self.invoke(self.codex, "rm outside loop/file")
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertTrue(result.stderr.strip())
            self.assertEqual(result.stdout.strip(), "")
