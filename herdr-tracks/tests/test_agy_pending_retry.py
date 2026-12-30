import unittest
from unittest import mock

import _paths  # noqa: F401
import test_agy_done_limit as driver
from test_agy_screen import SCREEN

FULL = SCREEN.format(command=driver.COMMAND)
UNSELECTED = FULL.replace("> 1.", "  1.")
SCREENS = {f"option {n}": UNSELECTED.replace(f"  {n}. ", f"> {n}. ") for n in (2, 3, 4)}
SCREENS["question"] = FULL.split("\n> 1.")[0]


class PendingRetryTest(unittest.TestCase):
    def test_done_prompt_after_dispatch_blocks_retry(self):
        for state, screen in SCREENS.items():
            with self.subTest(state=state), mock.patch.object(driver, "SCREEN", screen):
                code, result, sent = driver.run_drive(visible_from_start=False, max_fixes=1)
                self.assertEqual(sent, 1)
                self.assertEqual((code, result["status"], result.get("reason")),
                                 (3, "blocked", "approval_prompt"))
                self.assertIn(driver.COMMAND, result["screen"])


if __name__ == "__main__":
    unittest.main()
