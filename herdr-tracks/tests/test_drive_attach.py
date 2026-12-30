import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class RemoteDrive(unittest.TestCase):
    def test_attach(self):
        with mock.patch.object(hd, "MACHINE", None), mock.patch.object(hd.bounded_run, "run") as send:
            send.return_value = mock.Mock(returncode=0, stdout="{}")
            hd.herdr("agent", "list")
            send.assert_called_once()
            for args in [
                ("--remote", "user@host"),
                ("--remote", "user@host", "--session", "work"),
                ("--remote", "user@host", "--remote-keybindings", "local"),
            ]:
                with self.subTest(args=args):
                    send.reset_mock()
                    try:
                        hd.herdr(*args)
                    except (ValueError, RuntimeError, SystemExit):
                        pass
                    send.assert_not_called()
