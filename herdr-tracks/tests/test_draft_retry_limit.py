import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

from test_unsent_task import ClaudeDrive
import fake_herdr
import herdr_drive as hd


class EmptyPaneDrive(ClaudeDrive):
    def herdr(self, *a, check=True):
        if a[:2] == ("pane", "process-info"):
            return fake_herdr.idle_pane()
        if a[:2] == ("agent", "start"):
            self.started = True
        return super().herdr(*a, check=check)

    def run(self, kind):
        self.started = False
        argv = ["herdr_drive.py", "--name", self.name, "--task-file", self.task, "--schema-file", self.schema,
                "--use-pane", "pW", "--gh-user", "tester", "--kind", kind, "--box", self.box,
                "--cwd", self.tmp, "--poll-s", "0", "--role", "tester"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(hd, "herdr", side_effect=self.herdr), \
                mock.patch.object(hd, "agent_status", side_effect=lambda n: self.status(n) if self.started else None), \
                mock.patch.object(hd, "screen", side_effect=self.screen), mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out):
            try:
                hd.main()
            except SystemExit as e:
                return e.code, json.loads(out.getvalue().strip().splitlines()[-1])


class DraftRetryLimitTest(unittest.TestCase):
    def test_pending_draft_retries_to_limit_then_reports(self):
        for limit in (2, 3):
            with self.subTest(limit=limit), mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES=str(limit)):
                drive = EmptyPaneDrive()
                code, data = drive.run("claude")
                self.assertTrue(drive.started)
                self.assertEqual((code, data["status"]), (4, "failed"))
                self.assertEqual(drive.keys.count("enter"), limit)
                self.assertEqual(len(drive.prompts), 1)
                self.assertIn(drive.name, data["error"])
                self.assertRegex(data["error"], rf"(?<!\d){limit}\s*次")
                self.assertRegex(data["error"], r"\d+(?:\.\d+)?\s*秒")
