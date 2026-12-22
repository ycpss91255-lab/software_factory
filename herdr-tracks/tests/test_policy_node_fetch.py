import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


POLICY = Path(__file__).resolve().parents[1] / "shared" / "policy.py"


class ReadOnlyCommands(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "worktree" / "806" / "repo"
        self.root.mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)

    def verdict(self, command):
        result = subprocess.run(
            [sys.executable, "-I", POLICY, "check-command", "--role", "reviewer",
             "--cwd", self.root, "--worktree", self.root, command],
            capture_output=True, text=True,
        )
        return result.stdout.strip(), result.returncode

    def assertBlocked(self, command):
        self.assertIn(self.verdict(command), (("deny", 2), ("uncovered", 3)), command)

    def test_node_only_runs_repo_tests(self):
        tests = self.root / "tests"
        tests.mkdir()
        (tests / "sample.test.js").touch()
        (self.root / "app.js").touch()
        (self.root.parent / "outside.test.js").touch()
        self.assertEqual(self.verdict("node tests/sample.test.js"), ("allow", 0))
        for args in (
            "-e '1'", "-e1", "--eval=1", "-p 1", "-p1", "--print=1",
            "-r ./app.js tests/sample.test.js", "-r./app.js tests/sample.test.js",
            "--import=./app.js tests/sample.test.js", "", "-", "< app.js",
            "app.js", "../outside.test.js",
        ):
            with self.subTest(args=args):
                self.assertBlocked(f"node {args}".strip())
