import fcntl
import json
import subprocess
import tomllib
from pathlib import Path
from unittest import mock

import _paths
import lead_run
import test_merge_stale_base
from test_approve_in_process import ApprovalCase
from test_same_vendor_override import record


class StartupScreens(test_merge_stale_base.QueryScreens):
    def run(self, argv, **kw):
        if argv[:4] == ["gh", "pr", "view", "3"] and not self.failures.get("pr view"):
            return subprocess.CompletedProcess(argv, 0, '{"state":"CLOSED"}', "")
        return super().run(argv, **kw)


class StartupWaitTest(ApprovalCase):
    def prepare(self, failures, flags=()):
        self.tmp = _paths.tmpdir()
        self.screen = StartupScreens()
        self.screen.failures = dict(failures)
        self.flags = list(flags)
        self.same_vendor = False

    def cli(self, tmp):
        main = lead_run.main

        def with_flags(argv, home=None):
            if self.same_vendor:
                config = Path(argv[argv.index("--config") + 1])
                config.write_text(config.read_text().replace("[workspace]", 'final_review="codex"\n[workspace]', 1))
                record(argv[argv.index("--ws") + 1], tomllib.loads(config.read_text())["roles"])
            return main(argv + self.flags, home=home)

        with mock.patch.object(lead_run, "main", with_flags):
            return super().cli(tmp)

    def wait(self, seconds):
        if self.screen.failed:
            with Path(self.tmp, "box", "lead-7.lock").open() as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 100)
        super().wait(seconds)

    def test_first_comment_steps_recover(self):
        steps = [("pr view", "ignore-pr:3", ["--ignore-pr", "3"]),
                 ("issue view", "same-vendor:", []),
                 ("issue view", "skip-issue-lint:", ["--skip-issue-lint", "內文早於新格式"]),
                 ("issue view", "decision:coordinator-", ["--decision", "依原範圍繼續處理"])]
        for op, marker, flags in steps:
            for count in (0, 1):
                with self.subTest(marker=marker, failures=count):
                    self.prepare({op: count}, flags)
                    self.same_vendor = marker == "same-vendor:"
                    self.completed(self.tmp)
                    self.assertEqual(self.screen.failed, [op] * count)
                    self.assertEqual(self.screen.waits, [60] * count)
                    self.assertEqual(sum(marker in c for c in self.screen.comments), 1)
                    self.assertEqual(self.screen.events, [])
                    self.assertEqual(self.screen.attempts, 1)
                    self.assertTrue(self.screen.cleanup)
