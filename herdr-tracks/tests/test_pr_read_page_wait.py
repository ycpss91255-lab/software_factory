import unittest

import _paths
import lead_io
import lead_run
import test_lead_run as fixture
import test_pr_read_all as base


class ListPageWait(unittest.TestCase):
    def test_second_page_503_waits(self):
        for key in ("commits", "files", "comments", "reviews"):
            for path in ("verify", "merge"):
                with self.subTest(collection=key, path=path):
                    pr = base.Pull()
                    if key in ("comments", "reviews"):
                        pr.rows[key] = [dict(body="紀錄", author=dict(login="rev")) for _ in range(107)]
                        pr.totals[key] = 107
                    read = pr.gh

                    def gh(*args):
                        if "after=cursor100" in args and f"{key}(" in str(args):
                            raise lead_io.GhError("HTTP 503")
                        return read(*args)

                    pr.gh = gh
                    runner, _, _ = fixture.make(_paths.tmpdir(), drive=fixture.VerifyTest().happy_drive())
                    runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
                    with self.assertRaises(lead_run.Waiting) as wait:
                        if path == "verify":
                            runner.verify(7)
                        else:
                            runner.merge_guard(7, {"pr": 12, "head_sha": pr.head})
                    self.assertEqual(wait.exception.reason, "running")
