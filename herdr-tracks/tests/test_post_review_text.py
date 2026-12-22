import unittest

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import test_lead_run as tlr  # noqa: E402

SHA = "29c61bc6cc37cf5a7145d5693e13e3f0d604e054"
RESULT = "/ws/.box/i403-codex-review-standards.dddd562331f9bc82.result.json"
COMMENT = "/ws/.box/i403-codex-review-standards.dddd562331f9bc82.comment.md"


class ReviewTaskTextTest(unittest.TestCase):
    def setUp(self):
        self.r, _, _ = tlr.make(_paths.tmpdir())
        self.r.ctx.update(pr=12, round=2, head=SHA)

    def tasks(self):
        return {"spec": self.r.review_task("spec", 12), "standards": self.r.review_task("standards", 12),
                "final": self.r.final_task(2, [], {})}

    def test_reviewers_are_bound_to_the_reviewed_head(self):
        for name, t in self.tasks().items():
            with self.subTest(task=name):
                self.assertIn(f"審查對象：PR head {SHA}", t)

    def test_acceptance_tester_is_not_told_to_post_a_review(self):
        self.assertNotIn("post_review.py", self.r.review_task("tester", 12))


class SubmitMessageTest(unittest.TestCase):
    def test_dispatch_message_requires_post_review_with_the_literal_comment_file(self):
        msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", RESULT)
        self.assertIn(f"post_review.py --pr <n> --head <審查對象 SHA> --body-file {COMMENT}", msg)
        self.assertIn("不要把 gh pr review 與其他指令串接", msg)


if __name__ == "__main__":
    unittest.main()
