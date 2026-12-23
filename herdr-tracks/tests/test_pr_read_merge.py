import unittest

import _paths
import lead_run
import test_lead_run as fixture
import test_pr_read_all as base


class MergeRecheck(unittest.TestCase):
    def guard(self, pr):
        runner, _, _ = fixture.make(_paths.tmpdir())
        runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
        return runner.merge_guard(7, {"pr": 12, "head_sha": pr.head})

    def test_merge_stop_names_missing_rows(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = base.Pull(3)
                pr.totals[key] += 8
                report = self.guard(pr) or ""
                self.assertIn(key, report)
                self.assertRegex(report, r"(?<!\d)8(?!\d)")
