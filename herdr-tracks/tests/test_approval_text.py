import re
import unittest

import _paths  # noqa: F401
from test_lead_run import make


class ApprovalTextTest(unittest.TestCase):
    def test_tasks_explain_direct_approval_and_read_only_index(self):
        runner, _, _ = make(_paths.tmpdir())
        tasks = {
            "builder": runner.build_task(),
            "test_writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
        }
        for role, task in tasks.items():
            with self.subTest(role=role):
                guidance = "\n".join(line for line in task.splitlines() if "沙箱外" in line)
                for requirement in (r"git add", r"commit_tdd\.py", r"\bgh\b", "直接", "申請", "核准"):
                    self.assertRegex(guidance, requirement)
                self.assertTrue(re.search(r"(?:每次|每個|一次|一個)[^。\n]*只[^。\n]*一[個條道]?指令", task),
                                "未要求每次核准只放一個指令")
                index = "\n".join(line for line in task.splitlines() if "索引" in line)
                self.assertIn("唯讀", index)
                self.assertRegex(index, "刻意|有意|設計")
                self.assertRegex(index, r"(?:不|勿|禁止)[^。\n]*(?:故障|異常|受阻)")
