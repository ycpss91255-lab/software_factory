import json
from pathlib import Path
from unittest.mock import patch

import _paths
from test_lead_restart import ScriptedCase, ScriptedScreens


class QuotaScreens(ScriptedScreens):
    def __init__(self, delay):
        super().__init__([])
        self.delay = delay
        self.waited = 0
        self.reset = None
        self.attempts = []
        self.early = []

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if self.attempts and "codex" in name and (self.reset is None or self.waited < self.reset):
            self.early.append(name)
        if name.endswith("-review-spec"):
            task = Path(argv[argv.index("--task-file") + 1]).read_text()
            self.attempts.append((name, task))
            if len(self.attempts) == 1:
                self.reset = None if self.delay is None else self.waited + self.delay
                reset_at = None if self.reset is None else 1700000000 + self.reset
                return 3, json.dumps(dict(status="blocked", reason="quota", kind="codex",
                                          reset_at=reset_at, screen="You've hit your usage limit."))
        return super().drive(argv)


class DefaultQuotaTest(ScriptedCase):
    def test_agy_takes_over_when_codex_reports_unknown_reset(self):
        self.screen = QuotaScreens(None)
        drive = self.screen.drive
        attempts = []

        def record(argv):
            if argv[argv.index("--name") + 1].endswith("-review-spec"):
                attempts.append(argv[argv.index("--kind") + 1])
            return drive(argv)

        self.screen.drive = record
        self.completed(_paths.tmpdir())
        self.assertEqual(attempts, ["codex", "agy"])
        self.assertNotIn("needs-coordinator", self.screen.labels)
        self.assertEqual(self.screen.keys, [])


class FixedQuotaCase(ScriptedCase):
    def cli(self, tmp, **kwargs):
        settings = Path(tmp, "p_ws", ".herdr-tracks", "settings")
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "role_switch.json").write_text(json.dumps(
            dict(key="role_switch", value=dict(enabled=False))))
        return super().cli(tmp, **kwargs)


class LeadQuotaTest(FixedQuotaCase):
    def test_resume_same_review_after_quota_reset(self):
        self.screen = QuotaScreens(120)
        with patch("time.time", lambda: 1700000000 + self.screen.waited):
            rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.early, [])
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(len(self.screen.attempts), 2)
        self.assertEqual(self.screen.attempts[0], self.screen.attempts[1])
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.keys, [])

    def test_escalate_unknown_or_distant_reset(self):
        for delay in (None, 365 * 86400):
            with self.subTest(delay=delay):
                self.screen = QuotaScreens(delay)
                with patch("time.time", lambda: 1700000000 + self.screen.waited):
                    rc, result = self.cli(_paths.tmpdir())
                self.assertIn(rc, (2, 3), result)
                self.assertIn("needs-coordinator", self.screen.labels)
                report = json.dumps([result, self.screen.comments], ensure_ascii=False)
                self.assertIn("codex", report.lower())
                self.assertRegex(report, r"(?i)quota|額度")
                if delay is None:
                    self.assertRegex(report, r"(?i)unknown|未知|不明")
                else:
                    self.assertRegex(report, rf"2024|{1700000000 + self.screen.reset}")
                self.assertEqual(self.screen.early, [])
                self.assertEqual(self.screen.keys, [])
