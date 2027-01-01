import os
import unittest
from unittest import mock

from test_unsent_task import ClaudeDrive


class DraftRetryLimitTest(unittest.TestCase):
    def test_pending_draft_retries_to_limit_then_reports(self):
        for limit in (2, 3):
            with self.subTest(limit=limit), mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES=str(limit)):
                drive = ClaudeDrive()
                code, data = drive.run("claude")
                self.assertEqual((code, data["status"]), (4, "failed"))
                self.assertEqual(drive.keys.count("enter"), limit)
                self.assertEqual(len(drive.prompts), 1)
                self.assertIn(drive.name, data["error"])
                self.assertRegex(data["error"], rf"(?<!\d){limit}\s*次")
                self.assertRegex(data["error"], r"\d+(?:\.\d+)?\s*秒")
