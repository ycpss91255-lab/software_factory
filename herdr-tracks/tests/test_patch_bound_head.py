import unittest

import _paths  # noqa: F401
import round_restart as rr  # noqa: E402
from test_patch_verdict import pr_repo  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402


def bound(repo, head):
    s = Setup()
    s.r.wt_path = repo.path
    state = {"head": head}
    s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": state["head"],
                                  "head_ref": "feat/7-demo"}
    return s, state


class BoundHeadPatchIdTest(unittest.TestCase):
    def test_a_new_pr_head_with_a_different_diff_is_reviewed_again_while_the_worktree_lags(self):
        repo = pr_repo()
        head_a = repo.git("rev-parse", "HEAD")
        repo.write("b.py", "print(1)\n")
        repo.commit("fix: b")
        head_b = repo.git("rev-parse", "HEAD")
        repo.git("reset", "-q", "--hard", head_a)
        s, state = bound(repo, head_a)
        self.assertEqual(s.r.verify(7)["review"], "pass")
        state["head"] = head_b
        s.r.verify(7)
        self.assertIn("i7-claude-review-spec-r2", s.live())
        rec = rr.read_state(s.box, 7)["rounds"]["2"]
        self.assertNotIn("reused_from", rec)
        self.assertEqual(rec["head"], head_b)
        self.assertEqual(rec["patch_id"], rr.patch_id(repo.path, "origin/agent", head=head_b))

    def test_a_pr_head_missing_from_the_worktree_never_reuses_the_old_verdict(self):
        repo = pr_repo()
        s, state = bound(repo, repo.git("rev-parse", "HEAD"))
        self.assertEqual(s.r.verify(7)["review"], "pass")
        state["head"] = "c" * 40
        s.r.verify(7)
        self.assertIn("i7-claude-review-spec-r2", s.live())
        self.assertNotIn("reused_from", rr.read_state(s.box, 7)["rounds"]["2"])


if __name__ == "__main__":
    unittest.main()
