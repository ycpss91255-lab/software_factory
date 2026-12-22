import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from test_accept_replay import DISCOVER, ReplayRepo, red_message


APP = Path(__file__).resolve().parents[1]
TEST = "tests/test_calc.py"


class RemoteRedTest(unittest.TestCase):
    def setUp(self):
        self.repo = ReplayRepo(self)
        root = Path(self.repo.root)
        self.config = root / "config.toml"
        self.runner = root / "runner.py"
        self.log = root / "runs"
        self.local = root / "local"
        self.command = [sys.executable, "-I", str(self.runner)]
        self.configure(self.command)

    def configure(self, command):
        self.config.write_text(f"[test]\ncommand = {json.dumps(command)}\n")

    def invoke(self, script, *args):
        return subprocess.run(
            [sys.executable, "-I", APP / script, "--worktree", self.repo.wt, *args],
            env={**os.environ, "HERDR_TRACKS_CONFIG": str(self.config)},
            text=True, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=30,
        )

    def replay(self, offline=False):
        self.repo.write(TEST, f"from pathlib import Path\nPath({str(self.local)!r}).touch()\n"
                        "import sys\nsys.path.insert(0, str(Path.cwd()))\n"
                        "import unittest, calc\nclass Test(unittest.TestCase):\n"
                        "    def test_add(self):\n        self.assertEqual(calc.add(1, 2), 3)\n",
                        self.repo.wt)
        self.repo.green(self.repo.commit(red_message(DISCOVER), self.repo.wt))
        self.runner.write_text(
            "from pathlib import Path\nimport sys\n"
            "test, = sys.argv[1:]\n"
            "assert 'test_add' in Path(test).read_text()\n"
            "red = 'return 0' in Path('calc.py').read_text()\n"
            f"with Path({str(self.log)!r}).open('a') as log:\n"
            "    print(test, 'red' if red else 'green', file=log)\n"
            f"sys.exit({255 if offline else 1} if red else 0)\n"
        )
        return self.invoke("tools/accept.py", "--replay", "--branch", "topic",
                           "--base", "base", "--box", self.repo.box)

    def test_replay_routes_both_snapshots_to_configured_runner(self):
        result = self.replay()
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertEqual(self.log.read_text().splitlines(), [f"{TEST} red", f"{TEST} green"])

    def test_replay_connection_failure_is_not_red(self):
        result = self.replay(offline=True)
        self.assertNotEqual(result.returncode, 0, result.stdout)
        self.assertFalse(self.local.exists(), result.stdout)
        self.assertTrue(self.log.exists(), result.stdout)
        self.assertIn(f"{TEST} red", self.log.read_text().splitlines())
        self.assertIn("無法執行", result.stdout)
