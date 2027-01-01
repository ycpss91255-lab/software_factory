import os
import unittest
from unittest import mock

from test_draft_retry_limit import EmptyPaneDrive


class FirstTruncatedDrive(EmptyPaneDrive):
    def herdr(self, *a, check=True):
        result = super().herdr(*a, check=check)
        if a[:2] == ("agent", "prompt") and len(self.prompts) == 1:
            self.draft = a[3][10:]
        return result


class MixedDraftLimitTest(unittest.TestCase):
    def test_resend_and_enter_share_one_limit(self):
        for limit in (1, 2):
            with self.subTest(limit=limit), mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES=str(limit)):
                drive = FirstTruncatedDrive()
                code, data = drive.run("claude")
                self.assertTrue(drive.started)
                self.assertEqual((code, data["status"]), (4, "failed"), data)
                self.assertEqual(drive.prompts, [drive.prompts[0]] * 2)
                self.assertEqual(drive.keys, ["ctrl+u"] + ["enter"] * (limit - 1))
                self.assertIn(drive.name, data["error"])
                self.assertRegex(data["error"], rf"(?<!\d){limit}\s*次")
                self.assertFalse(os.path.exists(drive.state_path))
