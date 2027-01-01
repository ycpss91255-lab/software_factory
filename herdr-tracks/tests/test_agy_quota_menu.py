import time
import unittest
from datetime import datetime
from unittest.mock import patch

import _paths
from test_quota_drive import QuotaDrive

NOTICE = """⚠ You've reached your Google AI Ultra quota limit. Resets Jan 5 at 8:46 AM.
You are subscribed to the best Google AI plan.
Add AI credits:
"""
START = datetime(2027, 1, 1).timestamp()
RESET = datetime(2027, 1, 5, 8, 46).timestamp()


class Clock(datetime):
    @classmethod
    def now(cls, tz=None):
        return cls.fromtimestamp(time.time(), tz)


class AgyQuotaTest(unittest.TestCase):
    def check_reset(self, run, expected_sent):
        with patch("herdr_drive.datetime", Clock), patch("time.time", return_value=START):
            code, result = run.run()
        self.assertEqual(run.sent, expected_sent)
        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "quota"), result)
        self.assertEqual(result["reset_at"], RESET)

    def test_notice_with_at_reports_dated_reset(self):
        self.check_reset(QuotaDrive("agy", NOTICE), [])
