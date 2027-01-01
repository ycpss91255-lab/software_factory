import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class RemoteDrive(unittest.TestCase):
    def test_cmd(self):
        with mock.patch.dict(hd.SSH, target="win"), mock.patch.object(
            hd.bounded_run, "run"
        ) as bounded, mock.patch.object(hd.subprocess, "run") as direct:
            hd.ssh_run("echo ok && hostname")
            bounded.assert_called_once()
            for timeout, command in [(None, "echo ok; hostname"), (5, "echo ok;hostname")]:
                with self.subTest(timeout=timeout):
                    bounded.reset_mock()
                    direct.reset_mock()
                    try:
                        hd.ssh_run(command, timeout=timeout)
                    except (ValueError, RuntimeError, SystemExit):
                        pass
                    bounded.assert_not_called()
                    direct.assert_not_called()
