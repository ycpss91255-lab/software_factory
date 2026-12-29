import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

from test_go_lint import COMMAND, INVALID

POLICY = Path(__file__).resolve().parents[1] / "shared/policy.py"
ROLES = ("test_writer", "builder", "tester")


def verdict(role, command, config=""):
    with tempfile.TemporaryDirectory() as ws:
        path = Path(ws, "config.toml")
        path.write_text(config)
        wt = Path(ws, "worktree/1/x")
        (wt / "sub").mkdir(parents=True)
        result = subprocess.run(
            [sys.executable, "-I", POLICY, "check-command", "--role", role, "--cwd", wt,
             "--worktree", wt, "--box", Path(ws, ".box"), "--ws", ws, "--config-dir", ws, command],
            env=dict(os.environ, HERDR_TRACKS_CONFIG=str(path)), capture_output=True, text=True)
        return result.stdout.strip()


class GoPolicy(unittest.TestCase):
    def test_allow_go(self):
        for role in ROLES:
            for command in (COMMAND, "cd sub && go test ./... -count=1 -v -timeout 5s -race -tags unit"):
                with self.subTest(role=role, command=command):
                    self.assertEqual(verdict(role, command), "allow")

    def test_restrict_go(self):
        for role in ROLES:
            for args in INVALID:
                with self.subTest(role=role, args=args):
                    self.assertIn(verdict(role, "go test " + args), ("deny", "uncovered"))
