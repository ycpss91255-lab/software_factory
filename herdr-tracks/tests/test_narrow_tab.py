import json
import os
import unittest

import _paths
import coordinator
from fake_herdr import FakeHerdr
from idle_screens import COMPOSER
from test_lead_run import make
from test_round_restart_runner import LayoutDrive, RecIO


class LocalHerdr(FakeHerdr):
    def __init__(self):
        super().__init__(width=120, height=40)
        self.clients = []
        self.background = None
        self.narrow_reads = 0

    def start_background(self, width, height):
        if self.clients:
            raise AssertionError("使用者已連線")
        self.background = (width, height)
        self.w, self.h = self.background

    def stop_background(self):
        self.background = None
        self.w, self.h = self.clients[0] if self.clients else (120, 40)

    def __call__(self, argv):
        if argv[:2] == ["pane", "layout"] and self.clients == [(120, 40)]:
            self.narrow_reads += 1
            if self.narrow_reads == 5:
                self.clients = [(203, 60)]
                self.w, self.h = self.clients[0]
        if argv[:2] == ["agent", "start"]:
            self.add_agent(argv[2], argv[argv.index("--pane") + 1])
            return 0, "{}"
        if argv[:2] == ["agent", "read"]:
            return 0, COMPOSER["claude"]
        if argv[:2] == ["agent", "prompt"]:
            return 0, "{}"
        if argv[:2] in (["pane", "send-keys"], ["pane", "send-key"], ["tab", "focus"],
                        ["machine", "switch"], ["config", "set"]):
            raise AssertionError(argv)
        return super().__call__(argv)


class WorkerDrive(LayoutDrive):
    def __call__(self, argv):
        try:
            return super().__call__(argv)
        except Exception as exc:
            if "欄寬不足" not in str(exc) and "每欄最多" not in str(exc):
                raise
            return 4, json.dumps({"status": "failed", "error": str(exc)})


class NarrowTabTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        self.local = LocalHerdr()
        self.io = RecIO()
        self.drive = WorkerDrive(self.local, self.box)
        self.runner, _, _ = make(self.tmp, drive=self.drive, io=self.io, herdr_run=self.local)

    def dispatch(self):
        coordinator.dispatch(7, self.local, cwd="/w_ws", workspace="w1", box=self.box)

    def test_unattended_dispatch_supports_both_reviewers(self):
        self.dispatch()
        result = self.runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertIn("i7-claude-review-spec", self.drive.started)
        self.assertIn("i7-claude-review-standards", self.drive.started)
        self.assertEqual(self.local.texts, [])

    def test_narrow_window_reports_once_and_resumes_review(self):
        self.local.clients = [(203, 60)]
        self.local.w, self.local.h = self.local.clients[0]
        self.dispatch()

        def shrink(name):
            if name == "i7-codex-builder":
                self.local.clients = [(120, 40)]
                self.local.w, self.local.h = self.local.clients[0]

        self.drive.after_start = shrink
        result = self.runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.local.narrow_reads, 5)
        self.assertEqual(self.drive.started.count("i7-codex-builder"), 1)
        reports = [body for body in self.io.posted if "124" in body and "寬" in body]
        self.assertEqual(len(reports), 1, self.io.posted)
        self.assertNotIn("start_failed", "".join(self.io.posted))

    def test_last_team_releases_background(self):
        self.local.start_background(240, 72)
        self.dispatch()
        coordinator.dispatch(8, self.local, cwd="/w_ws", workspace="w1", box=self.box)
        first = coordinator.close_verified(7, self.local, box=self.box)
        self.assertEqual(first["residual"], [])
        self.assertIsNotNone(self.local.background)
        last = coordinator.close_verified(8, self.local, box=self.box)
        self.assertEqual(last["residual"], [])
        self.assertFalse(self.local.tabs)
        self.assertIsNone(self.local.background)

    def test_reconnected_window_controls_layout(self):
        self.local.start_background(240, 72)
        self.dispatch()
        self.local.clients = [(203, 60)]
        result = self.runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual((self.local.w, self.local.h), (203, 60))
        self.assertIsNone(self.local.background)
        self.assertEqual(self.local.texts, [])
