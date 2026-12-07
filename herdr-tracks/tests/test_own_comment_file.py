import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
import uncovered  # noqa: E402

AGENT = "i403-codex-review-standards"
HASH = "dddd562331f9bc82"
OWN = f"/ws/.box/{AGENT}.{HASH}.comment.md"
CWD = "/ws/.worktree/fix-403-x"
CTX = {"worktree": CWD, "box": "/ws/.box", "ws": "/ws", "agent": AGENT, "result_hash": HASH}
READ_ONLY = ("reviewer", "researcher")


class OwnCommentFileEditTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, paths, role, ctx=CTX):
        return approvals.classify_prompt(self.pol, role, {"type": "edit", "paths": paths}, ctx, CWD)

    def test_read_only_roles_may_write_own_comment_file(self):
        for role in READ_ONLY:
            v = self.d([OWN], role)
            self.assertEqual(v[0], "approve", (role, v))

    def test_writer_roles_still_allowed(self):
        for role in ("builder", "tester", "test_writer"):
            self.assertEqual(self.d([OWN], role)[0], "approve", role)

    def test_other_agent_or_round_comment_rejected(self):
        for role in READ_ONLY:
            for p in (f"/ws/.box/i403-codex-review-spec.{HASH}.comment.md",
                      f"/ws/.box/{AGENT}.0000000000000000.comment.md",
                      f"/ws/.box/{AGENT}.{HASH}.comment.txt",
                      f"/ws/.box/sub/{AGENT}.{HASH}.comment.md"):
                with self.subTest(role=role, p=p):
                    self.assertEqual(self.d([p], role)[0], "reject")

    def test_without_round_context_rejected(self):
        for drop in ("agent", "result_hash", "box"):
            ctx = {k: v for k, v in CTX.items() if k != drop}
            self.assertEqual(self.d([OWN], "reviewer", ctx=ctx)[0], "reject", drop)

    def test_comment_file_is_not_a_control_file(self):
        self.assertFalse(uncovered.control_file(CTX, OWN))

    def test_hard_linked_comment_name_rejected(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        box = os.path.join(root, ".box")
        os.makedirs(box)
        state = os.path.join(box, f"{AGENT}.state.json")
        with open(state, "w") as f:
            f.write("{}")
        own = os.path.join(box, f"{AGENT}.{HASH}.comment.md")
        os.link(state, own)
        ctx = dict(CTX, box=box, ws=root, worktree=os.path.join(root, "wt"))
        self.assertEqual(self.d([own], "reviewer", ctx=ctx)[0], "reject")


if __name__ == "__main__":
    unittest.main()
