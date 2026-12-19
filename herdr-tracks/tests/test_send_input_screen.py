import unittest

import _paths  # noqa: F401
import approval_prompt  # noqa: E402


FULL_SEND_INPUT = r"""    ▸ Running git add -p herdr-tracks/tests/test_body_lint.py


  Would you like to send input to terminal 95609?

  Environment: local

  Reason: Send input to an existing terminal. This terminal was launched outside the sandbox,
  bypassing any managed network proxy. The cwd is its launch directory; the terminal's current
  directory and state may have changed.

  Input: "y\nq\n"


› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


class FullScreenTest(unittest.TestCase):
    def test_recognizes_prompt_with_environment_and_reason(self):
        self.assertIsNotNone(approval_prompt.parse_prompt(FULL_SEND_INPUT))
