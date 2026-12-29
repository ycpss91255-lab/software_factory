import unittest

import _paths
import lead_io
import lead_run
import test_lead_run as fixture
import test_pr_read_all as base


class SourceRetry(unittest.TestCase):
    def test_source_recovers_after_503(self):
        pr = base.Pull(2)
        pr.messages[pr.ids[0]] = ("test(x): red — 新功能（#7）\n\n指令：python3 -m unittest\n"
                                  "失敗輸出摘要：FAIL: test_value\n為何因預期原因失敗：缺少值\n對應 seam：公開值")
        pr.messages[pr.head] = ("feat(x): 新功能（#7）\n\n指令：python3 -m unittest\n"
                                "通過輸出：OK\n\nRed: " + pr.ids[0])
        pr.rows["comments"] = [dict(body=" ".join(pr.ids))]
        pr.totals["comments"] = 1
        pr.rows["files"][-1]["path"] = "new.py"
        pr.diff = "diff --git a/new.py b/new.py\n--- /dev/null\n+++ b/new.py\n@@ -0,0 +1 @@\n+value = 1\n"
        read = pr.gh
        attempts = []

        def gh(*args):
            if any("/contents/new.py" in arg for arg in args):
                attempts.append(args)
                if len(attempts) == 1:
                    raise lead_io.GhError("HTTP 503")
            return read(*args)

        pr.gh = gh
        runner, _, _ = fixture.make(_paths.tmpdir(), drive=fixture.VerifyTest().happy_drive())
        runner.snapshot = lambda number: lead_run.fetch_snapshot(pr, "o/r", number)
        with self.subTest(stage="wait"):
            with self.assertRaises(lead_run.Waiting) as wait:
                runner.verify(7)
            self.assertEqual(wait.exception.reason, "running")
        self.assertEqual(len(attempts), 1)
        result = runner.verify(7)
        self.assertTrue(result.get("gates_ok"), result)
        self.assertEqual(len(attempts), 2)
