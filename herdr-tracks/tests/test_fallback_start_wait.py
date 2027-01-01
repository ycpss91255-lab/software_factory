import json
import subprocess
import unittest
from pathlib import Path

from test_drive_idle_fallback import FALLBACK
from test_drive_login_screen import AGY_IDLE
from test_quota_drive import QuotaDrive
from test_state_before_submit import STALLED, sent_result_path


class FallbackStart(QuotaDrive):
    def __init__(self, status):
        super().__init__("agy", AGY_IDLE, status=status)
        self.waits = 0
        self.message = ""
        self.on_prompt = self.stall

    def stall(self, message):
        self.message = message
        return STALLED

    def command(self, argv, **kwargs):
        if argv[:3] == ["herdr", "agent", "explain"]:
            return subprocess.CompletedProcess(argv, 0, json.dumps(FALLBACK), "")
        if argv[:3] == ["herdr", "agent", "wait"] and self.message:
            self.waits += 1
            if self.waits == 3:
                Path(sent_result_path(self.message)).write_text("{}")
        return super().command(argv, **kwargs)


class FallbackStartTest(unittest.TestCase):
    def test_unrecognized_work_after_stall_waits_for_result(self):
        for status in ("idle", "done"):
            with self.subTest(status=status):
                drive = FallbackStart(status)
                code, data = drive.run()
                self.assertEqual((code, data["status"]), (0, "ok"), data)
                self.assertEqual(drive.sent, ["prompt"])
                state = json.loads((drive.root / "box" / "i7-agy-builder.state.json").read_text())
                self.assertEqual(state["fixes"], 0)
