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
    def test_git_unknown(self):
        with tempfile.TemporaryDirectory() as box:
            task = Path(box, "task.json")
            task.write_text(json.dumps({}), encoding="utf-8")
            argv = ["herdr_drive", "--name", "worker", "--use-pane", "p1",
                    "--box", box, "--task-file", str(task), "--schema-file", str(task),
                    "--machine", "win", "--ssh-target", "win", "--remote-home", "C:/home",
                    "--cwd", r"C:\home\work", "--remote-box", "work/.box", "--gh-user", "worker"]
            for code, error, allowed in [
                (128, "fatal: not a git repository (or any of the parent directories): .git", True),
                (128, "fatal: cannot change to 'work/.box': No such file or directory", False),
                (255, "ssh: connect to host win port 22: Connection timed out", False),
            ]:
                probe = mock.Mock(returncode=code, stdout="", stderr=error)
                with (
                    self.subTest(error=error),
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(hd, "MACHINE", None),
                    mock.patch.dict(hd.SSH),
                    mock.patch.object(hd, "scp_get", return_value=False),
                    mock.patch.object(hd, "ssh_run", return_value=probe),
                    mock.patch.object(hd, "ensure_agent", side_effect=Started) as start,
                ):
                    try:
                        hd.run()
                    except (Started, SystemExit, ValueError, RuntimeError):
                        pass
                    self.assertEqual(start.called, allowed, error)
