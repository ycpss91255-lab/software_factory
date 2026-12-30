import json
import tempfile
import unittest

import _paths  # noqa: F401
import coordinator
import lead
from test_drive_login_screen import AGY_IDLE, COMPOSER, LOGIN, TRUST
from test_lead import FakeHerdr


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

    def test_blank_screen_reports_no_delivery_without_input(self):
        (code, message), inputs = self.forward("")
        self.assertEqual(inputs, [])
        self.assertNotEqual(code, 0)
        self.assertIn("未送出", message)

    def test_reply_sent_once_with_composer(self):
        result, inputs = self.forward(COMPOSER["claude"])
        self.assertEqual(result, (0, "sent"))
        self.assertEqual(inputs, [["agent", "prompt", "i7-claude-lead", "reply"]])


class DispatchScreen(unittest.TestCase):
    def dispatch(self, kind, frame, inputs):
        shell = FakeHerdr()
        started = False

        def run(argv):
            nonlocal started
            if argv[:2] == ["agent", "read"]:
                return 0, frame
            if started:
                inputs.append(argv)
            if argv[:2] == ["agent", "start"]:
                started = True
            return 0, json.dumps(shell(*argv))

        with tempfile.TemporaryDirectory() as box:
            coordinator.dispatch(7, run, cwd="/w_ws", kind=kind, box=box)

    def test_blocked_dispatch_reports_no_delivery_without_input(self):
        for kind, login in LOGIN.items():
            frames = BLOCKED if kind == "claude" else {"login": login, "unknown": BLOCKED["unknown"]}
            for stage, frame in {**frames, "blank": ""}.items():
                with self.subTest(kind=kind, stage=stage):
                    inputs = []
                    try:
                        with self.assertRaisesRegex(RuntimeError, "未送出"):
                            self.dispatch(kind, frame, inputs)
                    finally:
                        self.assertEqual([argv[:2] for argv in inputs], [])

    def test_dispatch_sends_one_brief_with_composer(self):
        for kind, frame in (*COMPOSER.items(), ("agy", AGY_IDLE)):
            with self.subTest(kind=kind):
                inputs = []
                self.dispatch(kind, frame, inputs)
                self.assertEqual([argv[:2] for argv in inputs], [["agent", "prompt"]])
                self.assertIn("#7", inputs[0][3])


class LaunchScreen(unittest.TestCase):
    def launch(self, frame, inputs):
        shell = FakeHerdr()
        started = False

        def herdr(*args):
            nonlocal started
            if args[:2] == ("agent", "read"):
                return {"raw": frame}
            if started:
                inputs.append(args)
            if args[:2] == ("agent", "start"):
                started = True
            return shell(*args)

        with tempfile.TemporaryDirectory() as box:
            return lead.launch(7, "cfg.toml", "ws1", "/work/proj_ws", "lead-acct",
                               coordinator="coord-main", herdr=herdr, box=box)

    def test_blocked_launch_reports_no_delivery_without_input(self):
        for stage, frame in BLOCKED.items():
            with self.subTest(stage=stage):
                inputs = []
                try:
                    with self.assertRaisesRegex(RuntimeError, "未送出"):
                        self.launch(frame, inputs)
                finally:
                    self.assertEqual([args[:2] for args in inputs], [])

    def test_blank_screen_reports_no_delivery_without_input(self):
        inputs = []
        try:
            with self.assertRaisesRegex(RuntimeError, "未送出"):
                self.launch("", inputs)
        finally:
            self.assertEqual([args[:2] for args in inputs], [])

    def test_launch_sends_one_brief_with_composer(self):
        inputs = []
        name = self.launch(COMPOSER["claude"], inputs)
        self.assertEqual(name, "i7-claude-lead")
        self.assertEqual([args[:3] for args in inputs], [("agent", "prompt", name)])
        self.assertIn("#7", inputs[0][3])
