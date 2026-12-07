import unittest

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import test_lead_run as tlr  # noqa: E402

HINT = "過長的單一字詞"


class LongTokenHintTest(unittest.TestCase):
    def test_submit_message_warns_against_long_single_tokens(self):
        msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", "/ws/.box/a.0123456789abcdef.result.json")
        self.assertTrue(HINT in msg, "交派訊息缺少避免過長單一字詞的提醒")
        self.assertIn("-f", msg)

    def test_every_role_task_warns_against_long_single_tokens(self):
        r, _, _ = tlr.make(_paths.tmpdir())
        r.ctx.update(pr=12, round=2)
        tasks = {"builder": r.build_task(), "test_writer": r.writer_task({"order": 1, "gh_user": "tw"}, None),
                 "final": r.final_task(2, [], {})}
        for axis in ("spec", "standards", "tester"):
            tasks[axis] = r.review_task(axis, 12)
        for name, t in tasks.items():
            with self.subTest(task=name):
                self.assertTrue(HINT in t, f"{name} 任務缺少避免過長單一字詞的提醒")
                self.assertTrue("gh api" in t, f"{name} 任務缺少 gh api 的寫法提示")


if __name__ == "__main__":
    unittest.main()
