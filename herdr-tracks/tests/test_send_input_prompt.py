import unittest

import _paths  # noqa: F401
import approval_prompt  # noqa: E402


SEND_INPUT = r"""  Would you like to send input to terminal 12345?

  Input: "y\nq\n"

› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


class SendInputTest(unittest.TestCase):
    def test_recognizes_terminal_input_prompt(self):
        prompt = approval_prompt.parse_prompt(SEND_INPUT)
        self.assertIsNotNone(prompt)
        self.assertNotEqual(prompt["type"], "unknown")
