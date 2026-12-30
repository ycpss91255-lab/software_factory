import unittest

import _paths  # noqa: F401
from test_agy_done_limit import COMMAND, run_drive


class AgyDoneTest(unittest.TestCase):
    def test_done_at_permission_prompt_blocks_without_retry(self):
        code, result, sent = run_drive(visible_from_start=False, max_fixes=1)
        self.assertEqual(sent, 1)
        self.assertEqual(code, 3)
        self.assertEqual((result["status"], result["reason"]), ("blocked", "approval_prompt"))
        self.assertIn(COMMAND, result["screen"])
