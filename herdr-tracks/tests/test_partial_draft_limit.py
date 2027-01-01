import os
import unittest
from unittest import mock

from test_draft_retry_limit import EmptyPaneDrive


class TruncatedDrive(EmptyPaneDrive):
    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[:2] == ("agent", "prompt"):
            self.draft = a[3][10:]
        return result


class PartialDraftLimitTest(unittest.TestCase):
    def test_truncated_draft_retries_full_task_to_limit(self):
        for limit in (1, 2):
            with self.subTest(limit=limit), mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES=str(limit)):
                drive = TruncatedDrive()
                code, data = drive.run("claude")
                self.assertTrue(drive.started)
                self.assertEqual((code, data["status"]), (4, "failed"), data)
                self.assertEqual(len(drive.prompts), limit + 1)
                self.assertEqual(drive.keys, ["ctrl+u"] * limit)
                self.assertEqual(drive.prompts[1:], [drive.prompts[0]] * limit)
                self.assertIn(drive.name, data["error"])
                self.assertRegex(data["error"], rf"(?<!\d){limit}\s*次")
                self.assertRegex(data["error"], r"每次等待\s*(?!0(?:\.0+)?\s*秒)\d+(?:\.\d+)?\s*秒")
