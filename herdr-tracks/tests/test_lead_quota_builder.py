import json
import time
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

import _paths
import test_approve_in_process as harness
from test_drive_login_screen import AGY_IDLE
from test_quota_drive import CODEX_IDLE, QuotaDrive, sent_result_path
from test_quota_screen import AGY
from test_lead_quota import FixedQuotaCase, QuotaScreens
from test_lead_restart import ScriptedScreens

NOW = 1700000000


class BuilderQuotaScreens(ScriptedScreens):
    def __init__(self, delay):
        super().__init__([])
        self.delay, self.waited, self.attempts = delay, 0, []

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-builder"):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            self.attempts.append((self.waited, name, task))
            if len(self.attempts) == 1:
                return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex", reset_at=NOW + self.delay,
                                          screen="You've hit your usage limit."))
        return super().drive(argv)


class RepeatedQuotaScreens(ScriptedScreens):
    def __init__(self):
        super().__init__([])
        self.waited = 0
        self.attempts = []
        self.agent = QuotaDrive("agy", AGY)

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-builder"):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            self.attempts.append((self.waited, name, task))
            if len(self.attempts) > 3:
                raise AssertionError(self.attempts)
            (self.agent.root / "task.md").write_text(task)
            code, data = self.agent.run()
            if code:
                return code, json.dumps(data)
        return super().drive(argv)


class NextDayQuotaScreens(BuilderQuotaScreens):
    def __init__(self):
        super().__init__(600)
        self.reviews = []

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-review-spec"):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            self.reviews.append((self.waited, name, task))
            if len(self.reviews) == 1:
                return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                          reset_at=NOW + 86400 + self.delay, screen="You've hit your usage limit."))
        reply = super().drive(argv)
        if name.endswith("-builder") and len(self.attempts) == 2:
            self.waited = 86400
        return reply


class LateQuotaScreens(RepeatedQuotaScreens):
    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-builder"):
            self.waited += 5
        return super().drive(argv)


class CachedPeerScreens(ScriptedScreens):
    def __init__(self):
        super().__init__([])
        self.waited = 0
        self.attempts = []
        self.finished = set()
        self.agent = QuotaDrive("codex", "You've hit your usage limit. Try again at 3:22 AM.")

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-review-standards"):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            self.attempts.append((name, task))
            (self.agent.root / "task.md").write_text(task)
            code, data = self.agent.run()
            if code:
                return code, json.dumps(data)
            return super().drive(argv)
        code, out = super().drive(argv)
        reply = dict(json.loads(out), cached=name in self.finished)
        self.finished.add(name)
        return code, json.dumps(reply)


class LeadQuotaBuilderTest(FixedQuotaCase):
    def test_cached_peer_result_does_not_block_review_after_recovery(self):
        self.screen = CachedPeerScreens()
        tmp = _paths.tmpdir()
        start = datetime(2026, 1, 15, 3, 20).timestamp()

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(time.time(), tz)

        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        with patch("herdr_drive.datetime", Clock), patch("time.time", lambda: start + self.screen.waited):
            for elapsed in (0, 600):
                self.screen.waited = max(self.screen.waited, elapsed)
                rc, result = self.cli(tmp)
                self.assertIn(rc, (2, 3), result)
                self.assertIn("needs-coordinator", self.screen.labels)
                self.assertEqual(self.screen.agent.sent, [])
                self.screen.issue_labels.clear()
                self.screen.labels.clear()
            self.screen.agent.screen = CODEX_IDLE
            self.screen.agent.on_prompt = finish
            rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.agent.sent, ["prompt"])
        self.assertEqual(self.screen.attempts[-1], self.screen.attempts[0])
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(self.screen.keys, [])

    def test_stale_reset_screen_escalates_then_same_box_resumes_builder(self):
        self.screen = RepeatedQuotaScreens()
        tmp = _paths.tmpdir()
        start = datetime(2026, 1, 15, 3, 20).timestamp()

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(time.time(), tz)

        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        config = harness.BASE_CFG.replace('coding="codex"', 'coding="agy"')
        with patch.object(harness, "BASE_CFG", config), patch("herdr_drive.datetime", Clock), \
                patch("time.time", lambda: start + self.screen.waited):
            rc, result = self.cli(tmp)
            self.assertIn(rc, (2, 3), result)
            self.assertIn("needs-coordinator", self.screen.labels)
            self.assertEqual([a[0] for a in self.screen.attempts], [0, 120])
            self.assertEqual(self.screen.agent.sent, [])
            self.assertEqual(self.screen.keys, [])
            self.screen.issue_labels.clear()
            self.screen.agent.screen = AGY_IDLE
            self.screen.agent.on_prompt = finish
            rc, result = self.cli(tmp)
            self.assertEqual(rc, 0, result)
            self.assertEqual(len(self.screen.attempts), 3)
            self.assertEqual(self.screen.attempts[2][1:], self.screen.attempts[0][1:])
            self.assertEqual(self.screen.agent.sent, ["prompt"])
            self.assertTrue(self.screen.built)

    def test_rerun_with_stale_quota_does_not_block_later_recovery(self):
        self.screen = RepeatedQuotaScreens()
        tmp = _paths.tmpdir()
        start = datetime(2026, 1, 15, 3, 20).timestamp()

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(time.time(), tz)

        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        config = harness.BASE_CFG.replace('coding="codex"', 'coding="agy"')
        with patch.object(harness, "BASE_CFG", config), patch("herdr_drive.datetime", Clock), \
                patch("time.time", lambda: start + self.screen.waited):
            rc, result = self.cli(tmp)
            self.assertIn(rc, (2, 3), result)
            self.assertIn("needs-coordinator", self.screen.labels)
            self.assertEqual([a[0] for a in self.screen.attempts], [0, 120])
            self.assertEqual(self.screen.agent.sent, [])
            self.assertEqual(self.screen.keys, [])
            self.screen.issue_labels.clear()
            original = self.screen.attempts[0][1:]
            self.screen.attempts.clear()
            self.screen.waited = 600
            rc, result = self.cli(tmp)
            self.assertIn(rc, (2, 3), result)
            self.assertEqual(self.screen.agent.sent, [])
            self.assertEqual(self.screen.keys, [])
            self.screen.issue_labels.clear()
            self.screen.agent.screen = AGY_IDLE
            self.screen.agent.on_prompt = finish
            rc, result = self.cli(tmp)
            self.assertEqual(rc, 0, result)
            self.assertEqual(self.screen.attempts[-1][1:], original)
            self.assertEqual(self.screen.agent.sent, ["prompt"])
            self.assertTrue(self.screen.built)

    def test_screen_read_seconds_after_reset_does_not_block_rerun(self):
        self.screen = LateQuotaScreens()
        tmp = _paths.tmpdir()
        start = datetime(2026, 1, 15, 3, 20).timestamp()

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(time.time(), tz)

        def finish(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        config = harness.BASE_CFG.replace('coding="codex"', 'coding="agy"')
        with patch.object(harness, "BASE_CFG", config), patch("herdr_drive.datetime", Clock), \
                patch("time.time", lambda: start + self.screen.waited):
            rc, result = self.cli(tmp)
            self.assertIn(rc, (2, 3), result)
            self.assertIn("needs-coordinator", self.screen.labels)
            self.assertEqual(len(self.screen.attempts), 2)
            self.assertGreater(self.screen.waited, 120)
            self.assertEqual(self.screen.agent.sent, [])
            self.assertEqual(self.screen.keys, [])
            self.screen.issue_labels.clear()
            self.screen.agent.screen = AGY_IDLE
            self.screen.agent.on_prompt = finish
            rc, result = self.cli(tmp)
            self.assertEqual(rc, 0, result)
            self.assertEqual(len(self.screen.attempts), 3)
            self.assertEqual(self.screen.attempts[2][1:], self.screen.attempts[0][1:])
            self.assertEqual(self.screen.agent.sent, ["prompt"])
            self.assertTrue(self.screen.built)

    def run_lead(self, tmp):
        with patch("time.time", lambda: NOW + self.screen.waited):
            return self.cli(tmp)

    def test_builder_resumes_same_task_after_reset_without_counting_failure(self):
        self.screen = BuilderQuotaScreens(600)
        rc, result = self.run_lead(_paths.tmpdir())
        self.assertEqual(rc, 0, result)
        self.assertEqual(len(self.screen.attempts), 2)
        first, second = self.screen.attempts
        self.assertEqual(first[1:], second[1:])
        self.assertGreaterEqual(second[0], 600)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.labels, [])
        self.assertEqual(self.screen.keys, [])

    def test_same_quota_screen_next_day_waits_and_resumes_after_earlier_recovery(self):
        self.screen = NextDayQuotaScreens()
        rc, result = self.run_lead(_paths.tmpdir())
        self.assertEqual(rc, 0, result)
        self.assertEqual(len(self.screen.attempts), 2)
        self.assertEqual(len(self.screen.reviews), 2)
        first, second = self.screen.reviews
        self.assertEqual(first[1:], second[1:])
        self.assertGreaterEqual(second[0], 86400 + 600)
        self.assertEqual(self.screen.labels, [])
        self.assertEqual(self.screen.keys, [])

    def test_rerun_before_recorded_reset_does_not_dispatch_same_vendor(self):
        self.screen = QuotaScreens(365 * 86400)
        tmp = _paths.tmpdir()
        for attempt in ("first", "rerun"):
            with self.subTest(attempt=attempt):
                rc, result = self.run_lead(tmp)
                self.assertIn(rc, (2, 3), result)
                self.assertEqual(self.screen.early, [])
                self.assertEqual(len(self.screen.attempts), 1)

    def test_rerun_after_unknown_reset_resumes_same_review(self):
        self.screen = QuotaScreens(None)
        tmp = _paths.tmpdir()
        rc, result = self.run_lead(tmp)
        self.assertIn(rc, (2, 3), result)
        self.assertEqual(len(self.screen.attempts), 1)
        self.screen.reset = 0
        self.screen.issue_labels.clear()
        rc, result = self.run_lead(tmp)
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(len(self.screen.attempts), 2)
        self.assertEqual(self.screen.attempts[0], self.screen.attempts[1])
        self.assertEqual(self.screen.keys, [])
