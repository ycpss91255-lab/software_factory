import unittest

import _paths
import test_lead_run as tlr


def make_runner():
    runner, _, _ = tlr.make(_paths.tmpdir())
    runner.ctx.update(pr=12, round=2, head="a" * 40)
    return runner


class SuiteTasksConfirmTest(unittest.TestCase):
    def test_acceptance_task_gives_the_record_line_the_gate_accepts(self):
        task = make_runner().review_task("tester", 12)
        self.assertTrue("完整測試通過：test --all (exit 0)" in task, "驗收任務沒有給出合併閘門認得的紀錄行")

    def test_non_acceptance_tasks_only_give_the_partial_run_command(self):
        runner = make_runner()
        local = {
            "builder": runner.build_task(),
            "fix": runner.build_task("修正缺漏"),
            "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
            "second_writer": runner.writer_task({"order": 2, "gh_user": "tw"}, "w1"),
        }
        others = {axis: runner.review_task(axis, 12) for axis in ("spec", "standards")}
        others["final"] = runner.final_task(2, [], {})
        others["redo_tester"] = runner.redo_handoff_task("tester", 2, ["缺欄位"])
        for role, task in {**local, **others}.items():
            with self.subTest(role=role):
                full = [line for line in task.splitlines() if "unittest discover" in line and " -p " not in line]
                self.assertEqual(len(full), 0, f"{role} 仍給出完整測試指令")
                if role in local:
                    self.assertTrue(any("unittest discover" in line and " -p " in line for line in task.splitlines()),
                                    f"{role} 沒有給出只跑部分測試檔的指令")
