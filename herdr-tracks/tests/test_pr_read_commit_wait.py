import unittest

import _paths
import lead_run
import test_lead_run as fixture
import test_pr_read_commit_files as pages


class CommitFileWait(unittest.TestCase):
    def test_second_page_503_waits(self):
        pr = pages.broken_second_page("HTTP 503")
        runner, _, _ = fixture.make(_paths.tmpdir(), drive=fixture.VerifyTest().happy_drive())
        runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
        with self.assertRaises(lead_run.Waiting) as wait:
            runner.verify(7)
        self.assertEqual(wait.exception.reason, "running")
