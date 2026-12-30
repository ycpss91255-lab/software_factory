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

            def decision(argv, command):
                result = invoke(argv, command)
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"]

            for argv in (claude, codex):
                with self.subTest(argv=argv):
                    self.assertEqual(decision(argv, "rm outside"), "allow")
            for command in ("rm repo/file", "rm repo/sub/../file", "rm alias/file",
                            "rm outside repo/file"):
                with self.subTest(command=command):
                    self.assertEqual(decision(claude, command), "ask")
                    result = invoke(codex, command)
                    with self.subTest(channel="exit"):
                        self.assertEqual(result.returncode, 2, result.stderr)
                    with self.subTest(channel="stderr"):
                        self.assertTrue(result.stderr.strip())
                    if result.stdout.strip():
                        output = json.loads(result.stdout)["hookSpecificOutput"]
                        self.assertNotIn(output.get("permissionDecision"), ("ask", "allow"))

    def test_codex_blocks_unresolvable_rm_target(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            (root / "loop").symlink_to("loop", target_is_directory=True)
            app = root / ".herdr-tracks" / "app"
            app.parent.mkdir()
            app.symlink_to(Path(__file__).resolve().parents[1], target_is_directory=True)
            config = ws_harness.codex_hooks(str(root))
            codex, = (
                shlex.split(hook["command"])
                for group in config["hooks"]["PreToolUse"] if group["matcher"] == "Bash"
                for hook in group["hooks"] if "gh_explicit_account.py" in hook["command"]
            )
            data = {"tool_name": "Bash", "cwd": str(root), "tool_input": {"command": "rm loop/file"}}
            result = subprocess.run(codex, cwd=root, input=json.dumps(data),
                                    capture_output=True, text=True, timeout=10)
            self.assertEqual(result.returncode, 2, result.stderr)
            self.assertTrue(result.stderr.strip())
            self.assertNotIn('"ask"', result.stdout)
