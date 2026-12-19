import unittest

import _paths
import test_lead_run as tlr


def tasks(ci_check=None):
    resolved = dict(tlr.RESOLVED,
                    accounts=dict(tlr.RESOLVED["accounts"], final_reviewer="fin", acceptance="acc", test_writer="tw"),
                    chain={"final_review": "claude", "acceptance": "codex", "test_writers": ["codex", "claude"]})
    if ci_check:
        resolved["full_suite_ci_check"] = ci_check
    runner, _, _ = tlr.make(_paths.tmpdir(), resolved=resolved)
    runner.ctx.update(pr=12, round=2, head="a" * 40)
    return {
        "builder": runner.build_task(),
        "fix": runner.build_task("修正缺漏"),
        "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
        "second_writer": runner.writer_task({"order": 2, "gh_user": "tw"}, "w1"),
        "tester": runner.review_task("tester", 12),
        "spec": runner.review_task("spec", 12),
        "standards": runner.review_task("standards", 12),
        "final": runner.final_task(2, [], {}),
        "redo_tester": runner.redo_handoff_task("tester", 2, ["缺欄位"]),
        "redo_final": runner.redo_handoff_task("final", 2, ["缺欄位"]),
    }


class SuiteVerifierTest(unittest.TestCase):
    def check_partial(self, assignments):
        for role, task in assignments.items():
            with self.subTest(role=role):
                self.assertFalse(any("unittest discover" in line and " -p " not in line
                                     for line in task.splitlines()), "仍給出完整測試指令")
                self.assertFalse("test --all" in task or "執行全套" in task)
                self.assertIn("-W", task)
                self.assertIn("PYTHONWARNINGS", task)
                if role in ("builder", "fix", "writer", "second_writer"):
                    self.assertIn("test --changed", task)
                    self.assertRegex(task, r"unittest discover.* -p ")

    def test_only_final_reviewer_runs_full_suite_without_ci(self):
        assignments = tasks()
        final = assignments.pop("final")
        self.check_partial(assignments)
        self.assertTrue("完整測試通過：test --all (exit 0)" in final, "最後把關缺完整測試紀錄行")
        self.assertIn("a" * 40, final)
        self.assertIn("--replay", final)
        self.assertTrue(any("unittest discover" in line and " -p " not in line for line in final.splitlines()))

    def test_ci_replaces_all_local_full_suite_runs(self):
        assignments = tasks("full-suite")
        self.check_partial(assignments)
        self.assertTrue("CI" in assignments["final"], "最後把關沒有交代由 CI 驗證")
