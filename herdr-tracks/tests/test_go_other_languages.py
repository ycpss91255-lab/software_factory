import os
from pathlib import Path
import unittest
from unittest.mock import patch

from test_accept_replay import DISCOVER, ReplayRepo, red_message, TEST_CALC

BATS = "test/bats/sum.bats"


class OtherLanguages(unittest.TestCase):
    def check(self, repo):
        config = Path(repo.root, "config.toml")
        config.write_text('[test]\ngo_command = ["just", "test", "go-path"]\n')
        path = repo.root + os.pathsep + os.environ["PATH"]
        with patch.dict(os.environ, HERDR_TRACKS_CONFIG=str(config), PATH=path):
            status, output = repo.replay()
        self.assertEqual(status, 0, output)

    def test_python_with_go_command(self):
        repo = ReplayRepo(self)
        repo.write("tests/test_calc.py", TEST_CALC.format(a=1, b=2, want=3), repo.wt)
        repo.green(repo.commit(red_message(DISCOVER, "FAIL: test_add"), repo.wt))
        self.check(repo)

    def test_bats_with_go_command(self):
        repo = ReplayRepo(self)
        repo.write(BATS, '@test "sum" { false; }\n', repo.wt)
        red = repo.commit(red_message(f"just test bats-path {BATS}", "not ok 1 sum"), repo.wt)
        repo.green(red, rel="fixed", body="done\n")
        stub = Path(repo.root, "just")
        stub.write_text(f"""#!/bin/sh
[ "$*" = "test bats-path {BATS}" ] || exit 2
[ -f fixed ] && echo 'ok 1 sum' && exit 0
echo 'not ok 1 sum'
exit 1
""")
        stub.chmod(0o755)
        self.check(repo)
