import unittest

import _paths  # noqa: F401
import coordinator
from test_drive_login_screen import COMPOSER, LOGIN, TRUST


FIRST = "❯ No, exit"
BLOCKED = {
    "login": LOGIN["claude"],
    "trust": TRUST,
    "project_partial": f"Quick safety check: Is this a project you created or one you trust?\n{FIRST}",
    "folder_partial": TRUST.split(FIRST, 1)[0] + FIRST,
    "unknown": "Loading workspace",
}


class ForwardReplyScreen(unittest.TestCase):
    def forward(self, frame):
        inputs = []

        def run(argv):
            if argv[:2] == ["agent", "read"]:
                return 0, frame
            inputs.append(argv)
            return 0, "sent"

        return coordinator.forward_reply(7, "reply", run), inputs

    def test_blocked_reply_reports_no_delivery_without_input(self):
        for stage, frame in BLOCKED.items():
            with self.subTest(stage=stage):
                (code, message), inputs = self.forward(frame)
                self.assertEqual(inputs, [])
                self.assertNotEqual(code, 0)
                self.assertIn("未送出", message)

    def test_reply_sent_once_with_composer(self):
        result, inputs = self.forward(COMPOSER["claude"])
        self.assertEqual(result, (0, "sent"))
        self.assertEqual(inputs, [["agent", "prompt", "i7-claude-lead", "reply"]])
