import json
from pathlib import Path
import shlex
import subprocess
import sys
import tempfile
import unittest


class AgyRmCliTest(unittest.TestCase):
    def test_rm_distinguishes_worktree_targets_from_outside(self):
        entry = Path(__file__).resolve().parents[1] / "hooks" / "gh_explicit_account.py"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            repo = root / "repo"
            subprocess.run(["git", "init", "-q", repo], check=True)
            inside = repo / "file"
            outside = root / "outside"
            inside.touch()
            outside.touch()
            (root / "sub").mkdir()
            (root / "alias").symlink_to(repo, target_is_directory=True)

            def invoke(*targets):
                command = shlex.join(["rm", *map(str, targets)])
                call = {"name": "run_command", "args": {"CommandLine": command}}
                result = subprocess.run(
                    [sys.executable, "-I", entry, "--agy"], cwd=root,
                    input=json.dumps({"toolCall": call}), text=True,
                    capture_output=True, timeout=10,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout

            self.assertEqual(invoke(outside), "")
            for targets in ((inside,), (root / "sub/../repo/file",),
                            (root / "alias/file",), (outside, inside)):
                with self.subTest(targets=targets):
                    output = invoke(*targets)
                    self.assertTrue(output.strip(), "樹內 rm 未收到保護決定")
                    response = json.loads(output)
                    self.assertEqual(response["decision"], "deny")
                    self.assertIn(str(repo), response["reason"])
                    self.assertIn("git rm", response["reason"])
