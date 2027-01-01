import os
import unittest
from pathlib import Path
from unittest import mock

from test_no_prompt_suggestion import box_screen
from test_quota_drive import QuotaDrive
from test_state_before_submit import STALLED, sent_result_path


class PendingDraft(QuotaDrive):
    def __init__(self, repair):
        super().__init__("claude", box_screen())
        self.repair = repair
        self.messages = []
        self.on_prompt = self.receive

    def receive(self, message):
        self.messages.append(message)
        if self.repair and len(self.messages) == 1:
            Path(sent_result_path(message)).write_text("[]")
            return "{}"
        self.screen = box_screen(message)
        return STALLED

    def enters(self):
        return [sent[-1] for sent in self.sent if sent != "prompt"]


class RepairDraftLimitTest(unittest.TestCase):
    def exhaust(self, repair):
        drive = PendingDraft(repair)
        with mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES="2"):
            code, data = drive.run()
        self.assertEqual((code, data["status"]), (4, "failed"), data)
        return drive, data["error"]

    def test_pending_repair_retries_to_limit_then_reports(self):
        drive, error = self.exhaust(repair=True)
        self.assertEqual(len(drive.messages), 2)
        self.assertIn("上一次結果不合格", drive.messages[1])
        self.assertEqual(drive.enters(), ["enter", "enter"])
        self.assertIn("交派後 agent 沒有開始動作", error)
        self.assertIn("i7-claude-builder", error)
        self.assertRegex(error, r"(?<!\d)2\s*次")
        self.assertRegex(error, r"\d+(?:\.\d+)?\s*秒")

    def test_report_distinguishes_first_task_from_repair(self):
        first_drive, first = self.exhaust(repair=False)
        _, repair = self.exhaust(repair=True)
        self.assertEqual(len(first_drive.messages), 1)
        for error in (first, repair):
            self.assertIn("交派後 agent 沒有開始動作", error)
        self.assertNotEqual(first, repair)
