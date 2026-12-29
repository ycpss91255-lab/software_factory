import unittest

import _paths  # noqa: F401
from test_agy_done_limit import COMMAND, run_drive


class AgyDoneDispatchTest(unittest.TestCase):
    def test_dispatch_is_not_sent_while_prompt_is_open(self):
        code, result, sent = run_drive(visible_from_start=True, max_fixes=1)
        self.assertEqual(sent, 0)
        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "approval_prompt"))
        self.assertIn(COMMAND, result["screen"])


if __name__ == "__main__":
    unittest.main()
