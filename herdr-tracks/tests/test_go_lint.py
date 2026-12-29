import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from test_accept_replay import red_message

LINT = Path(__file__).resolve().parents[1] / "gates/commit_lint.py"
COMMAND = "go test ./calc -run TestSum"
FAIL = "--- FAIL: TestSum (0.00s)"
INVALID = ("./calc -exec tool", "./calc -toolexec=tool", "./calc -o out",
           "../calc", "/outside", "./calc/../../outside", "./calc -json")


def lint(command, output):
    with tempfile.TemporaryDirectory() as root:
        path = Path(root, "msg")
        path.write_text(red_message(command, output), encoding="utf-8")
        return subprocess.run([sys.executable, "-I", LINT, path], capture_output=True, text=True)


class GoLint(unittest.TestCase):
    def test_go_failure(self):
        for command, output in [
            (COMMAND, FAIL),
            ("cd sub && go test ./... -count=1 -v -timeout 5s -race -tags unit", FAIL.replace("Sum", "Sum/case")),
        ]:
            with self.subTest(command=command):
                result = lint(command, output)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_red(self):
        commands = ["go test " + args for args in INVALID]
        commands.extend(["cd ../other && " + COMMAND, COMMAND + "\n  python3 -m unittest",
                         COMMAND + "\n  just test bats-path test/bats/a.bats"])
        for command in commands:
            with self.subTest(command=command):
                self.assertEqual(lint(command, FAIL + "\n  FAIL: test_add\n  not ok 1 add").returncode, 1)
        for output in ("ok calc 0.01s", "PASS", "FAIL: test_add", "not ok 1 add"):
            with self.subTest(output=output):
                self.assertEqual(lint(COMMAND, output).returncode, 1)
