import subprocess
import sys
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"


class GitOutputTest(unittest.TestCase):
    def test_reviewer_git_output_scope(self):
        for verb in ("diff", "log", "show"):
            for command, expected in (
                (f"git {verb} --output=/w/ws/.herdr-tracks/x HEAD", ("deny", 2)),
                (f"git {verb} --output /w/ws/other/x HEAD", ("deny", 2)),
                (f"git -C /w/ws/.herdr-tracks {verb} --output=x HEAD", ("deny", 2)),
                (f"sh -c 'git {verb} --output .herdr-tracks/x HEAD'", ("deny", 2)),
                (f"git {verb} --output=/w/ws/.box/x HEAD", ("deny", 2) if verb == "diff" else ("allow", 0)),
                (f"git {verb} --output /w/ws/.box/x HEAD", ("deny", 2) if verb == "diff" else ("allow", 0)),
                (f"git {verb} HEAD", ("allow", 0)),
            ):
                with self.subTest(command=command):
                    result = subprocess.run(
                        [sys.executable, "-I", str(POLICY), "check-command",
                         "--role", "reviewer", "--cwd", "/w/ws", "--box", "/w/ws/.box",
                         "--worktree", "/w/ws/worktree/1/x", command],
                        capture_output=True, text=True,
                    )
                    self.assertEqual((result.stdout.strip(), result.returncode), expected, result.stderr)
