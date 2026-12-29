import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest

import _paths  # noqa: F401
import ws_harness


class RmCliTest(unittest.TestCase):
    def test_codex_does_not_repeat_claude_ask_for_worktree_targets(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = root / "repo"
            subprocess.run(["git", "init", "-q", repo], check=True)
            (repo / "file").touch()
            (repo / "sub").mkdir()
            (root / "alias").symlink_to(repo, target_is_directory=True)
            (root / "outside").touch()
            app = root / ".herdr-tracks" / "app"
            app.parent.mkdir()
            app.symlink_to(Path(__file__).resolve().parents[1], target_is_directory=True)
            entry = app / "hooks" / "gh_explicit_account.py"
            config = ws_harness.codex_hooks(str(root))
            codex, = (
                shlex.split(hook["command"])
                for group in config["hooks"]["PreToolUse"] if group["matcher"] == "Bash"
                for hook in group["hooks"] if str(entry) in hook["command"]
            )
            claude = [sys.executable, "-I", entry]

            def invoke(argv, command):
                data = {"tool_name": "Bash", "cwd": str(root), "tool_input": {"command": command}}
                return subprocess.run(argv, cwd=root, input=json.dumps(data),
                                      capture_output=True, text=True, timeout=10)

            def decision(command):
                result = invoke(claude, command)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]

            self.assertEqual(decision("rm outside"), "allow")
            for command in ("rm repo/file", "rm repo/sub/../file", "rm alias/file",
                            "rm outside repo/file"):
                with self.subTest(command=command):
                    self.assertEqual(decision(command), "ask")
                    result = invoke(codex, command)
                    self.assertIn(result.returncode, (0, 2), result.stderr)
                    if result.stdout.strip():
                        output = json.loads(result.stdout)["hookSpecificOutput"]
                        self.assertNotIn(output.get("permissionDecision"), ("ask", "allow"))
                    if result.returncode == 2:
                        self.assertTrue(result.stderr.strip())
