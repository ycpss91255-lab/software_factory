import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class RemoteDrive(unittest.TestCase):
    def test_git_box(self):
        import sys
        import tempfile
        from pathlib import Path

        class Started(Exception):
            pass

        with tempfile.TemporaryDirectory() as box:
            task = Path(box, "task.json")
            task.write_text("{}", encoding="utf-8")
            for remote, inside_git, allowed in [
                ("work/project/.box", False, True),
                ("work/project/.box", True, False),
                (r"work\project\nested\.box", True, False),
            ]:
                argv = ["herdr_drive", "--name", "worker", "--use-pane", "p1",
                        "--box", box, "--task-file", str(task), "--schema-file", str(task),
                        "--machine", "win", "--ssh-target", "win", "--remote-home", "C:/home",
                        "--cwd", r"C:\home\work", "--remote-box", remote, "--gh-user", "worker"]
                probe = mock.Mock(returncode=0, stdout="true\n") if inside_git else mock.Mock(
                    returncode=128, stdout="", stderr="fatal: not a git repository")
                with (
                    self.subTest(remote=remote, inside_git=inside_git),
                    mock.patch.object(sys, "argv", argv),
                    mock.patch.object(hd, "MACHINE", None),
                    mock.patch.dict(hd.SSH),
                    mock.patch.object(hd, "scp_get", return_value=False),
                    mock.patch.object(hd, "ssh_run", return_value=probe),
                    mock.patch.object(hd, "ensure_agent", side_effect=Started) as start,
                ):
                    if allowed:
                        with self.assertRaises(Started):
                            hd.run()
                    else:
                        try:
                            hd.run()
                        except (Started, SystemExit, ValueError, RuntimeError):
                            pass
                        self.assertFalse(start.called, remote)
