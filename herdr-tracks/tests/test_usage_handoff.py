import contextlib
import io
import os
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import lead
import test_usage
from test_lead import FakeIO, OK
import test_lead_run
from test_lead_run import RESOLVED, make


class CompletionIO(FakeIO):
    def pr_snapshot(self, pr):
        return {}

    def cleanup(self, issue):
        self._cleaner(issue)
        super().cleanup(issue)


class HandoffTest(unittest.TestCase):
    def setUp(self):
        self.fixture = test_usage.UsageTest()
        self.fixture.setUp()
        self.addCleanup(self.fixture.doCleanups)

    def complete(self, dispatch_agy=False):
        home = self.fixture.home
        ws = self.fixture.ws
        client = CompletionIO([OK])
        err = io.StringIO()
        with patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                        CODEX_HOME=str(home / ".codex"), CLAUDE_CONFIG_DIR=str(home / ".claude")), \
                contextlib.redirect_stderr(err):
            if dispatch_agy:
                config = dict(RESOLVED, roles=dict(RESOLVED["roles"], coding="agy"))
                runner, drive, _ = make(str(home), ws=str(ws), box=str(ws / ".box"),
                                        resolved=config, drive=test_lead_run.VerifyTest().happy_drive())
                self.assertEqual(runner.verify(7)["review"], "pass")
                self.assertIn("i7-agy-builder", drive.tasks)
            else:
                runner, _, _ = make(str(home), ws=str(ws), box=str(ws / ".box"), io=client)
            runner.ctx["pr"] = 12
            runner.bind(client)
            client.resume_state = lambda issue: {"stage": "start"}
            client.fix_rounds = lambda issue: 0
            client.merge_guard = lambda issue, binding: None
            result = lead.run_issue(7, client)
        self.assertEqual(result["status"], "done")
        self.assertNotIn("incomplete", result)
        self.assertEqual([op for op in client.log if op in ("merge", "cleanup")], ["merge", "cleanup"])
        return client.comments[-1], err.getvalue()

    def test_dispatched_agy_without_usage(self):
        body, _ = self.complete(dispatch_agy=True)
        self.assertRegex(body, r"(?m)^\|\s*builder\s*\|\s*沒有資料\s*\|")

    def test_final_usage_table(self):
        self.fixture.claude("builder-session", issue=7, size=123)
        body, _ = self.complete()
        self.assertRegex(body, r"(?im)^\s*\|.*builder.*\|")
        self.assertRegex(body, r"(?m)^\s*\|.*\b137\b.*\|")
        self.assertNotIn("private-dialog", body)
        self.assertNotIn(str(self.fixture.home), body)

    def test_unreadable_usage_warns_after_merge(self):
        for root in (".claude/projects", ".codex/sessions"):
            path = self.fixture.home / root
            path.parent.mkdir(exist_ok=True)
            path.touch()
        body, err = self.complete()
        self.assertRegex(body + err, r"(?i)(警告|warn)")
