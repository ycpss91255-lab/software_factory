import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import policy  # noqa: E402

AGENT = "i403-codex-review-standards"
HASH = "dddd562331f9bc82"
RESULT = f"/ws/.box/{AGENT}.{HASH}.result.json"
COMMENT = f"/ws/.box/{AGENT}.{HASH}.comment.md"
CTX = {"worktree": "/ws/.worktree/fix-403-x", "box": "/ws/.box", "ws": "/ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "


class SubmitMessageCommentFileTest(unittest.TestCase):
    def test_names_round_comment_file_and_body_file(self):
        msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", RESULT)
        self.assertIn(COMMENT, msg)
        self.assertIn(f"--body-file {COMMENT}", msg)
        self.assertIn("--body／-b", msg)
        self.assertIn(RESULT, msg)

    def test_remote_result_ref_keeps_same_base(self):
        ref = "C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.result.json"
        msg = hd.submit_message("t", "s", ref)
        self.assertIn("C:/Users/<user>/ws/.box/i9-codex-builder.0123456789abcdef.comment.md", msg)

    def test_instructed_command_allowed_for_reviewer(self):
        cmd = TOK + f"gh pr review 479 --comment --body-file {COMMENT}"
        self.assertEqual(policy.decide_command(policy.load(), "reviewer", cmd, CTX, CTX["worktree"])[0], "allow")


if __name__ == "__main__":
    unittest.main()
