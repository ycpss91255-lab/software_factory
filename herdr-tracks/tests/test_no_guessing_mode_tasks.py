import re
import tempfile
import unittest

import _paths  # noqa: F401
from test_lead_run import make


class ModeTaskTest(unittest.TestCase):
    def test_role_tasks_use_the_three_comment_modes(self):
        with tempfile.TemporaryDirectory() as directory:
            runner, _, _ = make(directory)
            runner.ctx.update(pr=12, round=2, head="a" * 40)
            tasks = {
                "writer": runner.writer_task({"order": 1, "gh_user": "tw"}, None),
                "builder": runner.build_task(),
                "fix": runner.build_task("修正缺漏"),
                "final": runner.final_task(2, [], {}),
            }
            for axis in ("spec", "standards", "tester"):
                tasks[axis] = runner.review_task(axis, 12)
        for role, task in tasks.items():
            usage = "\n".join(line for line in task.splitlines() if "body_lint.py" in line)
            with self.subTest(role=role):
                self.assertNotRegex(usage, r"body_lint\.py['\"]?\s+comment\b")
                for mode in ("handoff", "review", "decision"):
                    self.assertRegex(usage, rf"\b{mode}\b")


if __name__ == "__main__":
    unittest.main()
