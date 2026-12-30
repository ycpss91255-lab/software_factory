import json
import unittest

import _paths  # noqa: F401
import herdr_drive as drive
from test_quota_screen import AGY


class ClassificationTest(unittest.TestCase):
    def test_quota_reports_reset(self):
        recorded = {
            "agy": (AGY, "3:22 AM"),
            "claude": ("You've hit your weekly limit · resets Dec 10, 10am (Asia/Taipei)", "Dec 10, 10am"),
        }
        unverified = {"codex": ("You've hit your usage limit. Try again at 5:30 PM.", "5:30 PM")}
        for kind, (screen, reset) in {**recorded, **unverified}.items():
            with self.subTest(kind=kind):
                block = drive.classify_block(screen, "/w")
                self.assertEqual(block["reason"], "quota")
                self.assertIn(reset, json.dumps(block, ensure_ascii=False))

    def test_quota_unknown_reset(self):
        block = drive.classify_block(AGY.replace(" Resets 3:22 AM.", ""), "/w")
        self.assertEqual(block["reason"], "quota")
        self.assertRegex(json.dumps(block, ensure_ascii=False), r"(?i)未知|不明|unknown")

    def test_message_about_quota_is_not_a_block(self):
        for text in ("請檢查 quota limit 和 Add AI credits 的提示", "› " + AGY.splitlines()[0]):
            self.assertNotEqual(drive.classify_block(text, "/w")["reason"], "quota")
