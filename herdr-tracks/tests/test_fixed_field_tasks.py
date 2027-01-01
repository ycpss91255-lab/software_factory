import unittest

import _paths
from test_lead_run import make


class FixedFieldTasksTest(unittest.TestCase):
    def tasks(self, cycle):
        runner, _, _ = make(_paths.tmpdir())
        runner.ctx.update(pr=12, round=cycle, head="a" * 40)
        feedback = "請重新檢查" if cycle > 1 else None
        return {
            "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None, feedback),
            "standards": runner.review_task("standards", 12),
        }

    def test_first_round_flags_free_text_routing(self):
        for role, task in self.tasks(1).items():
            with self.subTest(role=role):
                guidance = "\n".join(line for line in task.splitlines() if "自由文字" in line)
                self.assertIn("自由文字", guidance)
                self.assertRegex(guidance, "第一輪|首輪|第 1 輪")
                self.assertRegex(guidance, "指出|提出|回報")
                self.assertRegex(guidance, "不得|禁止|不可|不能")
                self.assertRegex(guidance, "分流|流程判斷|流程決策")
                self.assertRegex(guidance, "固定欄位|固定值")
                self.assertRegex(guidance, "缺少|缺漏|缺失")
                self.assertRegex(guidance, "不合格|無效|不合法")
                self.assertIn("嚴格", guidance)
