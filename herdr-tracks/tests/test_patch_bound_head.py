import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
import round_restart as rr  # noqa: E402
from test_patch_verdict import pr_repo  # noqa: E402
from test_review_handoff_gate import GOOD, cmt  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402
from test_stale_verdict import RUNNING  # noqa: E402
from test_two_stage_review import FINAL_PASS, two_stage  # noqa: E402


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
        self.assertIn("i7-claude-review-spec-r2", s.drive.started)
        rec = rr.read_state(s.box, 7)["rounds"]["2"]
        self.assertNotIn("reused_from", rec)
        self.assertEqual(rec["head"], head_b)
        self.assertEqual(rec["patch_id"], rr.patch_id(repo.path, "origin/agent", head=head_b))

    def test_a_pr_head_missing_from_the_worktree_never_reuses_the_old_verdict(self):
        repo = pr_repo()
        s, state = bound(repo, repo.git("rev-parse", "HEAD"))
        self.assertEqual(s.r.verify(7)["review"], "pass")
        s.io.local_head = state["head"]
        s.io.fetch_error = "fatal: remote error: upload-pack: not our ref"
        state["head"] = "c" * 40
        calls = list(s.drive.calls)
        result = s.r.verify(7)
        self.assertIn("取得 PR head", result["blocker"])
        self.assertNotIn("review", result)
        self.assertEqual(s.drive.calls, calls)
        self.assertNotIn("i7-claude-review-spec-r2", s.drive.started)
        self.assertNotIn("2", rr.read_state(s.box, 7)["rounds"])



class TwoStageMergeGuardTest(unittest.TestCase):
    def test_merge_guard_refuses_a_new_head_until_its_own_two_stage_review_passes(self):
        repo = pr_repo()
        head_a = repo.git("rev-parse", "HEAD")
        repo.write("b.py", "print(1)\n")
        repo.commit("fix: b")
        head_b = repo.git("rev-parse", "HEAD")
        repo.git("reset", "-q", "--hard", head_a)
        s = two_stage(final=(FINAL_PASS, RUNNING))
        s.r.wt_path = repo.path
        state = {"head": head_a}
        s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": state["head"],
                                      "head_ref": "feat/7-demo"}

        def hand_off(head):
            s.io.snap = dict(s.io.snap, comments=[cmt(dict(GOOD, head_sha=head), author="fin-acct",
                                                      prose="## final-r1 最後把關")])
        hand_off(head_a)
        self.assertEqual(s.r.verify(7)["review"], "pass")
        self.assertIsNone(s.r.merge_guard(7, {"repo": "o/r", "pr": 12, "base": "agent", "head_sha": head_a}))
        bind_b = {"repo": "o/r", "pr": 12, "base": "agent", "head_sha": head_b}
        self.assertIsNotNone(s.r.merge_guard(7, bind_b))
        state["head"] = head_b
        with self.assertRaises(lead_run.Waiting):
            s.r.verify(7)
        hand_off(head_b)
        self.assertIsNotNone(s.r.merge_guard(7, bind_b))


if __name__ == "__main__":
    unittest.main()
