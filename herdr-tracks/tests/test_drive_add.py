import unittest
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402


class RemoteDrive(unittest.TestCase):
    def test_add(self):
        with mock.patch.object(hd.bounded_run, "run") as send:
            send.return_value = mock.Mock(returncode=0, stdout="{}")
            with mock.patch.object(hd, "MACHINE", None):
                hd.herdr("machine", "list")
                send.assert_called_once()
                send.reset_mock()
            for machine in (None, "win"):
                with self.subTest(machine=machine), mock.patch.object(hd, "MACHINE", machine):
                    send.reset_mock()
                    try:
                        hd.herdr("machine", "add", "user@host", "--label", "node")
                    except (ValueError, RuntimeError, SystemExit):
                        pass
                    send.assert_not_called()
