import unittest

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import policy  # noqa: E402
import test_lead_run as tlr  # noqa: E402

AGENT = "i403-codex-review-standards"
HASH = "dddd562331f9bc82"
RESULT = f"/ws/.box/{AGENT}.{HASH}.result.json"
COMMENT = f"/ws/.box/{AGENT}.{HASH}.comment.md"
CTX = {"worktree": "/ws/.worktree/fix-403-x", "box": "/ws/.box", "ws": "/ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "


class SubmitMessageCommentFileTest(unittest.TestCase):
    def test_names_round_comment_and_result_files(self):
        msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", RESULT)
        self.assertIn(COMMENT, msg)
        self.assertIn(RESULT, msg)

    def test_comment_file_is_not_paired_with_a_send_flag(self):
        remote = "C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.result.json"
        cases = {"local": (RESULT, COMMENT),
                 "remote": (remote, "C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.comment.md")}
        for name, (result, comment) in cases.items():
            with self.subTest(ref=name):
                msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", result)
                self.assertIn(comment, msg)
                self.assertNotIn(f"--body-file {comment}", msg)

    def test_remote_result_ref_keeps_same_base(self):
        ref = "C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.result.json"
        msg = hd.submit_message("t", "s", ref)
        self.assertIn("C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.comment.md", msg)

    def test_direct_review_command_denied_for_reviewer_pointing_to_post_review(self):
        cmd = TOK + f"gh pr review 479 --comment --body-file {COMMENT}"
        v, why = policy.decide_command(policy.load(), "reviewer", cmd, CTX, CTX["worktree"])
        self.assertEqual(v, "deny", why)
        self.assertIn("post_review.py", why)


class LeadRunTaskTextTest(unittest.TestCase):
    def setUp(self):
        self.r, _, _ = tlr.make(_paths.tmpdir())
        self.r.ctx.update(pr=12, round=2)

    def test_shared_rules_require_body_file_for_every_role(self):
        tasks = {"builder": self.r.build_task(), "test_writer": self.r.writer_task({"order": 1, "gh_user": "tw"}, None)}
        for axis in ("spec", "standards", "tester"):
            tasks[axis] = self.r.review_task(axis, 12)
        tasks["final"] = self.r.final_task(2, [], {})
        for name, t in tasks.items():
            with self.subTest(task=name):
                self.assertIn("<box>/<agent>.<hash>.comment.md", t)
                self.assertIn("--body-file", t)
                self.assertIn("不得用 --body／-b", t)

    def test_review_steps_write_comment_file(self):
        for axis in ("spec", "standards"):
            with self.subTest(axis=axis):
                self.assertIn("留言檔", self.r.review_task(axis, 12))
        self.assertIn("留言檔", self.r.final_task(2, [], {}))
        self.assertNotRegex(self.r.final_task(2, [], {}), r"gh pr review --comment 送出")


if __name__ == "__main__":
    unittest.main()
