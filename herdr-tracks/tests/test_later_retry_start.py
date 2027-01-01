import os
import unittest
from unittest import mock

from test_draft_retry_limit import EmptyPaneDrive


class SecondRetryDrive(EmptyPaneDrive):
    def herdr(self, *a, check=True):
        if a[1:2] == ("send-keys",) and self.keys.count("enter") == 1:
            self.retry_starts = True
        return super().herdr(*a, check=check)


class LaterRetryStartTest(unittest.TestCase):
    def test_retries_stop_once_second_retry_starts_agent(self):
        drive = SecondRetryDrive()
        with mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES="3"):
            code, data = drive.run("claude")
        self.assertTrue(drive.started)
        self.assertEqual((code, data["status"], data.get("agent_status")), (5, "running", "working"), data)
        self.assertEqual(drive.keys, ["enter", "enter"])
        self.assertEqual(len(drive.prompts), 1)
        self.assertEqual(drive.state()["phase"], "submitted")
