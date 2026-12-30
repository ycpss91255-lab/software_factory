import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class Started(Exception):
    pass


class RemoteHost:
    def __init__(self, in_worktree):
        self.in_worktree = in_worktree
        self.box_exists = False

    def __call__(self, cmd, stdin=None, timeout=None):
        if "mkdir" in cmd:
            self.box_exists = True
        if "git " not in cmd:
            return mock.Mock(returncode=0, stdout="", stderr="")
        if ".box" in cmd and not self.box_exists:
            return mock.Mock(returncode=128, stdout="",
                             stderr="fatal: cannot change to 'work/.box': No such file or directory")
        if self.in_worktree:
            return mock.Mock(returncode=0, stdout="true\n", stderr="")
        return mock.Mock(returncode=128, stdout="",
                         stderr="fatal: not a git repository (or any of the parent directories): .git")


class RemoteDrive(unittest.TestCase):
    def test_first_box(self):
        with tempfile.TemporaryDirectory() as box:
            task = Path(box, "task.json")
            task.write_text("{}", encoding="utf-8")
            argv = ["herdr_drive", "--name", "worker", "--use-pane", "p1",
                    "--box", box, "--task-file", str(task), "--schema-file", str(task),
                    "--machine", "win", "--ssh-target", "win", "--remote-home", "C:/home",
                    "--cwd", r"C:\home\work", "--remote-box", "work/.box", "--gh-user", "worker"]
            for in_worktree in (False, True):
                with (
                    self.subTest(in_worktree=in_worktree),
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(hd, "MACHINE", None),
                    mock.patch.dict(hd.SSH),
                    mock.patch.object(hd, "scp_get", return_value=False),
                    mock.patch.object(hd, "ssh_run", side_effect=RemoteHost(in_worktree)),
                    mock.patch.object(hd, "ensure_agent", side_effect=Started) as start,
                ):
                    try:
                        hd.run()
                    except (Started, SystemExit, ValueError, RuntimeError):
                        pass
                    self.assertEqual(start.called, not in_worktree)
