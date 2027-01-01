import unittest

import _paths
import test_lead_run as tlr


class QuietTasksTest(unittest.TestCase):
    def test_shared_chat_rule_preserves_evidence(self):
        runner, _, _ = tlr.make(_paths.tmpdir())
        runner.ctx.update(pr=12, round=2, head="a" * 40)
        tasks = {
            "lead": runner._rules("lead"),
            "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
            "builder": runner.build_task(),
            "final": runner.final_task(2, [], {}),
        }
        for axis in ("spec", "standards", "tester"):
            tasks[axis] = runner.review_task(axis, 12)
        captured = []
        runner.acct = dict(runner.acct, researcher="research")
        runner._step = lambda name, kind, account, role, task, schema: captured.append(task)
        runner._research_sections("需求", ["驗收標準"])
        tasks["researcher"] = captured[0]
        rule = ("- 對話：不寫開場、計畫、進度說明、逐步解說與結尾摘要，不重貼指令輸出、檔案內容或交接全文。"
                "照常核對，發現與根據寫入結果檔欄位，不在對話重述。結束時只回覆 DONE。")
        for role, task in tasks.items():
            with self.subTest(role=role):
                lines = [line for line in task.splitlines() if "DONE" in line]
                self.assertEqual(lines, [rule])
                self.assertLessEqual(len(lines[0]), 200)
                self.assertNotIn("i-have-adhd", task.lower())
