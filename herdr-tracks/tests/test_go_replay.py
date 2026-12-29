import json
import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from test_accept_replay import ReplayRepo, red_message
from test_go_lint import COMMAND, FAIL


def replay(case, summary, actual, tool="go", command=COMMAND, green_code=0):
    repo = ReplayRepo(case)
    repo.write("calc/sum_test.go", "package calc\n", repo.wt)
    red = repo.commit(red_message(command, summary), repo.wt)
    repo.green(red, rel="calc/sum.go", body="package calc\n")
    root = Path(repo.root)
    config = root / "config.toml"
    config.write_text('[test]\ngo_command = ["just", "test", "go-path"]\n' if tool == "just" else "")
    (root / "git").symlink_to(shutil.which("git"))
    log = root / "calls"
    if tool:
        exe = root / tool
        exe.write_text(f"""#!{sys.executable}
import json, sys
from pathlib import Path
green = Path('calc/sum.go').exists()
with open({str(log)!r}, 'a') as stream:
    print(json.dumps([green, *sys.argv[1:]]), file=stream)
print('ok calc' if green else {actual!r})
sys.exit({green_code} if green else 1)
""")
        exe.chmod(0o755)
    with patch.dict(os.environ, PATH=str(root), HERDR_TRACKS_CONFIG=str(config)):
        status, output = repo.replay()
    calls = [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []
    return status, output, calls


class GoReplay(unittest.TestCase):
    def test_go_pair(self):
        status, output, calls = replay(self, FAIL, FAIL)
        self.assertEqual(status, 0, output)
        self.assertEqual(calls, [[green, "test", "./calc", "-run", "TestSum"] for green in (False, True)])

    def test_subtest_identity(self):
        summary = FAIL + "\n  " + FAIL.replace("Sum", "Sum/one")
        for name in ("one", "two"):
            with self.subTest(name=name):
                status, output, _ = replay(self, summary, summary.replace("one", name))
                self.assertEqual(status == 0, name == "one", output)

    def test_wrong_name_or_failing_green(self):
        for actual, code in [(FAIL.replace("Sum", "Other"), 0), (FAIL, 1)]:
            with self.subTest(actual=actual):
                status, output, _ = replay(self, FAIL, actual, green_code=code)
                self.assertNotEqual(status, 0, output)
