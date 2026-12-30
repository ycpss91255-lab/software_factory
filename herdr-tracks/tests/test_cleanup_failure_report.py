import json
import tempfile
import unittest

import _paths  # noqa: F401
import lead_io
from test_lead_run import make


class CleanupFailureReportTest(unittest.TestCase):
    def test_report_lists_only_failures_after_long_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx["pr"] = 12
            runner.agents_closed = True
            results = [
                dict(kind="pane", id="p1", name="closed-pane", status="done", output="x" * 250),
                dict(kind="worktree", id="feat/7-demo", name="feat/7-demo", status="failed",
                     output="worktree/7/demo 有未提交內容"),
                dict(kind="trust", id="worktree/7/demo-r2", name="worktree/7/demo-r2",
                     status="failed", output="信任記錄刪除失敗"),
            ]
            runner.sh = lambda argv, timeout: (1, json.dumps({"results": results, "skipped": []},
                                                            ensure_ascii=False))
            with self.assertRaises(lead_io.RequestError) as raised:
                runner.cleanup(7)
            report = str(raised.exception)
            self.assertIn("worktree/7/demo", report)
            self.assertIn("未提交", report)
            self.assertIn("信任記錄刪除失敗", report)
            self.assertNotIn("closed-pane", report)
            self.assertNotIn("x" * 20, report)
