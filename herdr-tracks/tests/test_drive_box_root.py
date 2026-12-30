import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class Started(Exception):
    pass


class RemoteDrive(unittest.TestCase):
    def test_box_root(self):
        outside_git = mock.Mock(returncode=128, stdout="", stderr="fatal: not a git repository")
        with tempfile.TemporaryDirectory() as box:
            task = Path(box, "task.json")
            task.write_text(json.dumps({}), encoding="utf-8")
            for remote, allowed in [("work/.box", True), ("work", False), ("work/.box/..", False)]:
                argv = ["herdr_drive", "--name", "worker", "--use-pane", "p1",
                        "--box", box, "--task-file", str(task), "--schema-file", str(task),
                        "--machine", "win", "--ssh-target", "win", "--remote-home", "C:/home",
                        "--cwd", r"C:\home\work", "--remote-box", remote, "--gh-user", "worker"]
                with (
                    self.subTest(remote=remote),
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(hd, "MACHINE", None),
                    mock.patch.dict(hd.SSH),
                    mock.patch.object(hd, "scp_get", return_value=False),
                    mock.patch.object(hd, "ssh_run", return_value=outside_git),
                    mock.patch.object(hd, "ensure_agent", side_effect=Started) as start,
                ):
                    try:
                        hd.run()
                    except (Started, SystemExit, ValueError, RuntimeError):
                        pass
                    self.assertEqual(start.called, allowed, remote)
