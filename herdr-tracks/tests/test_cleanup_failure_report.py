import json
import tempfile
import unittest

import _paths  # noqa: F401
import lead
import lead_io
from test_lead_run import make
from test_team_close import MERGED_STAGE, TeamIO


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

    def test_posted_escalation_keeps_every_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = make(tmp)
            runner.ctx["pr"] = 12
            runner.agents_closed = True
            kept = [f"worktree/7/demo-{name}（分支 feat/7-demo-{name}）{reason}，不刪除，請處理後重跑收尾"
                    for name, reason in (("first-attempt-of-the-lead-change", "有未提交變更"),
                                         ("second-attempt-of-the-lead-change", "有未推送的提交"),
                                         ("third-attempt-of-the-lead-change", "舊 PR 仍開啟"))]
            results = [dict(kind="pane", id="p1", name="closed-pane", status="done", output="")]
            results += [dict(kind="worktree", id=f"w{i}", name=f"w{i}", status="failed", output=text)
                        for i, text in enumerate(kept)]
            runner.sh = lambda argv, timeout: (1, json.dumps({"results": results, "skipped": []},
                                                            ensure_ascii=False))
            io = TeamIO(resume=MERGED_STAGE)
            io.cleanup = runner.cleanup
            self.assertNotEqual(lead.run_issue(7, io)["status"], "done")
            posted = io.comments[-1]
            for text in kept:
                self.assertIn(text, posted)
            self.assertNotIn("closed-pane", posted)
