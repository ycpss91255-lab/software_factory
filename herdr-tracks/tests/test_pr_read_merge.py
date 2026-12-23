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

    def test_merge_head_mismatch(self):
        pr = base.Pull(3)
        pr.rows["commits"][-1] = dict(oid="b" * 40)
        report = self.guard(pr) or ""
        self.assertRegex(report, r"(?i)head|末筆|最後|版本")
        base.check_report(self, report, "commits", 3, 3, pr.head)

    def test_merge_stop_names_missing_rows(self):
        for key in ("commits", "files", "comments", "reviews"):
            with self.subTest(collection=key):
                pr = base.Pull(3)
                pr.totals[key] += 8
                report = self.guard(pr) or ""
                self.assertIn(key, report)
                self.assertRegex(report, r"(?<!\d)8(?!\d)")
                read = len(pr.rows[key])
                base.check_report(self, report, key, read, read + 8, pr.head)
