import unittest
from unittest import mock

import _paths  # noqa: F401
import test_agy_done_limit as driver


SCREENS = {
    "second": driver.SCREEN.replace("> 1.", "  1.").replace("  2.", "> 2."),
    "question": driver.SCREEN.split("\n> 1.")[0],
}


class PendingOptionsTest(unittest.TestCase):
    def test_blocked_prompt_prevents_rejection_and_dispatch_when_task_changes(self):
        for state, screen in SCREENS.items():
            with self.subTest(state=state), mock.patch.object(driver, "SCREEN", screen):
                code, result, sent = driver.run_drive(visible_from_start=True, max_fixes=1, superseded=True)
                self.assertEqual(sent, 0)
                self.assertEqual((code, result["status"], result.get("reason")),
                                 (3, "blocked", "approval_prompt"))

    def test_done_prompt_blocks_dispatch(self):
        for state, screen in SCREENS.items():
            with self.subTest(state=state), mock.patch.object(driver, "SCREEN", screen):
                code, result, sent = driver.run_drive(visible_from_start=True, max_fixes=1)
                self.assertEqual(sent, 0)
                self.assertEqual((code, result["status"], result.get("reason")),
                                 (3, "blocked", "approval_prompt"))
                self.assertIn(driver.COMMAND, result["screen"])
