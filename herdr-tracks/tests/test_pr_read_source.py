import unittest

import _paths
import lead_io
import lead_run
import test_lead_run as fixture
import test_pr_read_drift as drift


class SourceTemporaryFailure(unittest.TestCase):
    def test_source_timeout_and_quota_wait(self):
        for error in ("dial tcp: i/o timeout", "HTTP 403: API rate limit exceeded", "HTTP 502: Bad Gateway"):
            with self.subTest(error=error):
                pr = drift.small()
                pr.diff = "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+value = 1\n"
                read = pr.gh

                def gh(*args):
                    if any("/contents/new.py" in arg for arg in args):
                        raise lead_io.GhError(error)
                    return read(*args)

                pr.gh = gh
                runner, _, _ = fixture.make(_paths.tmpdir(), drive=fixture.VerifyTest().happy_drive())
                runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
                with self.assertRaises(lead_run.Waiting) as wait:
                    runner.verify(7)
                self.assertEqual(wait.exception.reason, "running")
