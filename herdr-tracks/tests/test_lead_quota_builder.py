import json
from pathlib import Path
from unittest.mock import patch

import _paths
from test_lead_quota import QuotaScreens
from test_lead_restart import ScriptedCase, ScriptedScreens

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


class LeadQuotaBuilderTest(ScriptedCase):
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
