import unittest

import _paths
import test_lead_run as tlr


class SuiteTasksTest(unittest.TestCase):
    def test_only_acceptance_runs_the_full_suite(self):
        runner, _, _ = tlr.make(_paths.tmpdir())
        runner.ctx.update(pr=12, round=2, head="a" * 40)
        local = {
            "builder": runner.build_task(),
            "fix": runner.build_task("修正缺漏"),
            "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
        }
        review = {axis: runner.review_task(axis, 12) for axis in ("spec", "standards")}
        review["final"] = runner.final_task(2, [], {})
        for role, task in {**local, **review}.items():
            with self.subTest(role=role):
                self.assertFalse("執行全套" in task, f"{role} 仍要求執行全套")
                self.assertIn("-W", task)
                self.assertIn("PYTHONWARNINGS", task)
                if role in local:
                    self.assertIn("test --changed", task)
                    self.assertNotIn("test --all", task)
                else:
                    self.assertRegex(task, r"(引用|沿用)[^。\n]*驗收[^。\n]*(完整測試|全套)")
                    self.assertIn("--replay", task)
        acceptance = runner.review_task("tester", 12)
        self.assertIn("test --all", acceptance)
        self.assertIn("a" * 40, acceptance)
        self.assertRegex(acceptance, r"(完整測試|test --all)[^。\n]*(記錄|紀錄|留言)")
