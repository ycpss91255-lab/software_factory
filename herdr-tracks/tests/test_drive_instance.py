import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import team_layout as tl  # noqa: E402
from test_team_layout_wiring import drive_args  # noqa: E402


class DriveInstanceTest(unittest.TestCase):
    def ensure(self, a):
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: {}), \
                mock.patch.object(hd, "wait_shell_ready", return_value=None), \
                mock.patch.object(hd.time, "sleep"), \
                mock.patch.object(tl, "ensure_slot", return_value={"pane_id": "p9", "tab_id": "t", "created": True,
                                                                     "warnings": []}) as ens:
            try:
                hd.ensure_agent(a)
            except Exception:  # noqa: BLE001
                pass
        return ens

    def test_instance_is_passed_to_the_layout_slot(self):
        ens = self.ensure(drive_args(name="i7-codex-test-writer", role="tester", instance=3))
        args, kw = ens.call_args
        self.assertEqual(args[:2], ("i7", "tester"))
        self.assertEqual(kw.get("instance"), 3)

    def test_without_instance_the_first_slot_is_used(self):
        ens = self.ensure(drive_args())
        _, kw = ens.call_args
        self.assertEqual(kw.get("instance", 1), 1)


if __name__ == "__main__":
    unittest.main()
