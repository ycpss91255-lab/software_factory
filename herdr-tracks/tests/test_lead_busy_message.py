import unittest

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
from test_start_pane_busy import BUSY, NewPaneHerdr, dispatch_lead, start_lead  # noqa: E402


class OccupiedPane(NewPaneHerdr):
    def __call__(self, *args, check=True):
        if args[:2] == ("pane", "process-info") and self.typed:
            return {"result": {"process_info": {
                "shell_pid": 10,
                "foreground_processes": [
                    {"pid": 10, "name": "fish"},
                    {"pid": 11, "name": "log-writer"},
                    {"pid": 12, "name": "sync-helper"},
                ],
            }}}
        return super().__call__(*args, check=check)


class LeadBusyMessageTest(unittest.TestCase):
    def test_exhausted_lead_start_lists_foreground_processes(self):
        for path, start in (("launch", start_lead), ("dispatch", dispatch_lead)):
            with self.subTest(path=path):
                fake = OccupiedPane([BUSY] * 50)
                with self.assertRaises(RuntimeError) as cm:
                    start(fake)
                self.assertEqual(fake.starts(), hd.START_ATTEMPTS)
                message = str(cm.exception)
                self.assertEqual(hd.herdr_code(message), BUSY)
                self.assertEqual([n for n in ("log-writer", "sync-helper") if n in message],
                                 ["log-writer", "sync-helper"])


if __name__ == "__main__":
    unittest.main()
