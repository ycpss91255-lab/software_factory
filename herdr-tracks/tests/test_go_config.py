import os
from pathlib import Path
import shutil
import unittest
from unittest.mock import patch

from test_accept_replay import ReplayRepo, red_message
from test_go_lint import COMMAND, FAIL

STUB = f"""#!/bin/sh
echo "$*" >> "$(dirname "$0")/calls"
[ -f calc/sum.go ] && echo 'ok calc' && exit 0
echo '{FAIL}'
exit 1
"""


class CombinedConfig(unittest.TestCase):
    def test_test_command_does_not_run_go(self):
        for tool, setting, call in (
                ("go", "", "test ./calc -run TestSum"),
                ("just", 'go_command = ["just", "test", "go-path"]\n', "test go-path ./calc -run TestSum")):
            with self.subTest(tool=tool):
                repo = ReplayRepo(self)
                root = Path(repo.root)
                repo.write("calc/sum_test.go", "package calc\n", repo.wt)
                red = repo.commit(red_message(COMMAND, FAIL), repo.wt)
                repo.green(red, rel="calc/sum.go", body="package calc\n")
                for name in ("git", "dirname"):
                    (root / name).symlink_to(shutil.which(name))
                (root / tool).write_text(STUB)
                (root / tool).chmod(0o755)
                config = root / "config.toml"
                config.write_text('[test]\ncommand = ["just", "test", "file"]\n' + setting)
                with patch.dict(os.environ, PATH=str(root), HERDR_TRACKS_CONFIG=str(config)):
                    status, output = repo.replay()
                self.assertEqual(status, 0, output)
                self.assertEqual((root / "calls").read_text().splitlines(), [call, call])
