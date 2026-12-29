import os
from pathlib import Path
import shutil
import sys
import unittest
from unittest.mock import patch

from test_accept_replay import ReplayRepo, red_message
from test_go_lint import FAIL


class GoPackageReplay(unittest.TestCase):
    def test_reject_external_package_before_execution(self):
        for wrapper in (False, True):
            for external in ("red", "green"):
                with self.subTest(wrapper=wrapper, external=external):
                    self.check_snapshot(wrapper, external)

    def check_snapshot(self, wrapper, external):
        repo = ReplayRepo(self)
        root = Path(repo.root)
        outside = root / "outside"
        outside.mkdir()
        repo.write("module/calc/sum_test.go", "package calc\n", repo.wt)
        link = Path(repo.wt, "module/pkg")
        link.symlink_to(outside if external == "red" else "calc")
        command = "cd module && go test ./pkg -run TestSum"
        red = repo.commit(red_message(command, FAIL), repo.wt)
        link.unlink()
        link.symlink_to(outside if external == "green" else "calc")
        repo.green(red, rel="module/calc/sum.go", body="package calc\n")

        (root / "git").symlink_to(shutil.which("git"))
        config = root / "config.toml"
        config.write_text('[test]\ngo_command = ["just", "test", "go-path"]\n' if wrapper else "")
        tool = root / ("just" if wrapper else "go")
        log = root / "calls"
        tool.write_text(f"""#!{sys.executable}
from pathlib import Path
green = Path("calc/sum.go").exists()
with open({str(log)!r}, "a") as stream:
    print("green" if green else "red", file=stream)
print("ok calc" if green else {FAIL!r})
raise SystemExit(0 if green else 1)
""")
        tool.chmod(0o755)
        with patch.dict(os.environ, PATH=str(root), HERDR_TRACKS_CONFIG=str(config)):
            status, output = repo.replay()
        calls = log.read_text().splitlines() if log.exists() else []
        self.assertNotIn(external, calls, output)
        if external == "green":
            self.assertEqual(calls, ["red"], output)
        self.assertNotEqual(status, 0, output)
