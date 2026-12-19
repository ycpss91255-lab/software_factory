import os
import tempfile
import unittest

import _paths  # noqa: F401
import approval_prompt  # noqa: E402
import approvals  # noqa: E402
import policy  # noqa: E402
from test_approvals import CTX, CWD, FakeHerdr  # noqa: E402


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

    def test_handle_rejects_full_screen(self):
        herdr = FakeHerdr(FULL_SEND_INPUT)
        with tempfile.TemporaryDirectory() as d:
            res = approvals.handle(policy.load(), "test_writer", "codex", "i7-codex-builder", CTX, CWD, herdr,
                                   os.path.join(d, "approvals.jsonl"))
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(herdr.keys(), [("p9", "esc")])
        self.assertRegex(res["basis"], r"git add\s+(?!-)[^\s]+|git commit\s+-(?:m|F)\b")
