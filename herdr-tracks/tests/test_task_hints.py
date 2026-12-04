"""lead_run 任務文字補齊原本只在 JS 流程腳本的提示（#316）：決策記錄、大型整理另開 issue、refactor_check.py、不 fork。"""
import os
import shutil
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402

REFACTOR_CMD = "python3 -I herdr-tracks/use/refactor_check.py --repo . origin/agent..HEAD"


class TaskHintsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.r, _, _ = tlr.make(self.tmp)
        self.tasks = {"builder": self.r.build_task()}
        for axis in ("spec", "standards", "tester"):
            self.tasks[axis] = self.r.review_task(axis, 12)

    def test_every_task_has_decision_record_rule_and_no_fork(self):
        for who, t in self.tasks.items():
            with self.subTest(task=who):
                self.assertIn("決策留言", t)
                self.assertIn("只在 pane 或對話裡做的決定視為沒發生", t)
                self.assertIn("references/decisions.md", t)
                self.assertIn("不使用 fork", t)

    def test_builder_large_cleanup_goes_to_separate_issue(self):
        self.assertIn("大型整理另開 issue", self.tasks["builder"])

    def test_standards_reviewer_runs_refactor_check(self):
        self.assertIn("refactor_check.py", self.tasks["standards"])

    def test_refactor_check_command_allowed_for_reviewer(self):
        ctx = {"worktree": "/w/demo_ws/worktree/7/demo", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
        self.assertEqual(policy.decide_command(policy.load(), "reviewer", REFACTOR_CMD, ctx, ctx["worktree"])[0], "allow")


if __name__ == "__main__":
    unittest.main()
