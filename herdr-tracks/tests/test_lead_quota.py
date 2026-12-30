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


class LeadQuotaTest(ScriptedCase):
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
