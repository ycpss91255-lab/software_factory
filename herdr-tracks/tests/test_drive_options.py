import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class RemoteDrive(unittest.TestCase):
    def test_options(self):
        with mock.patch.object(hd, "MACHINE", None), mock.patch.object(hd.bounded_run, "run") as send:
            send.return_value = mock.Mock(returncode=0, stdout="{}")
            hd.herdr("--session", "work", "agent", "list")
            send.assert_called_once()
            for args in [
                ("--session", "work"),
                ("--machine", "win"),
                ("--session", "work", "machine", "add", "user@host", "--label", "node"),
                ("--session", "work", "machine", "reconnect", "node"),
            ]:
                with self.subTest(args=args):
                    send.reset_mock()
                    try:
                        hd.herdr(*args)
                    except (ValueError, RuntimeError, SystemExit):
                        pass
                    send.assert_not_called()
