import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
from fake_herdr import idle_pane


class StartSent(Exception):
    pass


def check_start(case, remote, allowed, inside_git=False, first=False, code=128,
                error="fatal: not a git repository"):
    box_exists = not first

    def process(args, **kwargs):
        nonlocal box_exists
        result = subprocess.CompletedProcess(args, 0, "", "")
        if args[0] == "git" and args[-1] == "--show-toplevel":
            return subprocess.CompletedProcess(args, 128, "", "fatal: not a git repository")
        if args[0] == "ssh":
            cmd = args[-1]
            if "mkdir" in cmd:
                box_exists = True
            if "git " in cmd:
                if ".box" in cmd and not box_exists:
                    return subprocess.CompletedProcess(
                        args, 128, "", "fatal: cannot change to 'work/.box': No such file or directory")
                if inside_git:
                    return subprocess.CompletedProcess(args, 0, "true\n", "")
                return subprocess.CompletedProcess(args, code, "", error)
            return result
        if args[0] == "scp" or args[3:] == ["agent", "get", "worker"]:
            return subprocess.CompletedProcess(args, 1, "", "not found")
        if args[:3] == ["herdr", "--machine", "win"]:
            if args[3:] == ["pane", "process-info", "--pane", "p1"]:
                return subprocess.CompletedProcess(args, 0, json.dumps(idle_pane()), "")
            if args[3:6] == ["agent", "start", "worker"]:
                raise StartSent
            if args[3:5] in (["pane", "wait-output"], ["pane", "run"]):
                return result
        raise AssertionError(args)

    with tempfile.TemporaryDirectory() as box:
        task = Path(box, "task.json")
        task.write_text("{}", encoding="utf-8")
        argv = ["herdr_drive", "--name", "worker", "--use-pane", "p1",
                "--box", box, "--task-file", str(task), "--schema-file", str(task),
                "--machine", "win", "--ssh-target", "win", "--remote-home", "C:/home",
                "--cwd", r"C:\home\work", "--remote-box", remote, "--gh-user", "worker"]
        with (
            mock.patch.object(sys, "argv", argv),
            mock.patch.object(hd, "MACHINE", None),
            mock.patch.dict(hd.SSH),
            mock.patch("subprocess.run", side_effect=process),
            mock.patch("bounded_run.run", side_effect=process),
            case.assertRaises(StartSent if allowed else SystemExit),
        ):
            hd.run()


class RemoteDrive(unittest.TestCase):
    def test_cwd(self):
        for remote, inside_git, allowed in [
            ("work/.box", False, True),
            ("other/.box", False, False),
            ("work2/.box", False, False),
            (r"work\..\other\.box", False, False),
        ]:
            with self.subTest(remote=remote):
                check_start(self, remote, allowed, inside_git)
