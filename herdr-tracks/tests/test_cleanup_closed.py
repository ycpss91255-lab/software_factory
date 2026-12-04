"""cleanup.py --closed-unmerged（#217）：PR 已關閉未合併的 worktree 清理。
放行條件：本機 tip 已在遠端、worktree 無未提交內容；否則整份拒絕並說明。"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import cleanup  # noqa: E402
from test_cleanup import PRUNE, cmds, mkplan  # noqa: E402

PRUNE_CLOSED = ["bash", PRUNE, "<ws>", "--branch", "feat/7-demo", "--closed-unmerged"]


class PlanClosedUnmergedTest(unittest.TestCase):
    def test_closed_with_flag_is_allowed_and_prune_gets_the_flag(self):
        p = mkplan(pr_state="CLOSED", closed_unmerged=True)
        self.assertTrue(p["allowed"])
        self.assertIn(PRUNE_CLOSED, cmds(p))

    def test_closed_without_flag_is_still_refused(self):
        p = mkplan(pr_state="CLOSED")
        self.assertFalse(p["allowed"])
        self.assertIn("--closed-unmerged", p["reason"])

    def test_open_with_flag_is_refused(self):
        p = mkplan(pr_state="OPEN", closed_unmerged=True)
        self.assertFalse(p["allowed"])
        self.assertEqual(p["items"], [])

    def test_merged_with_flag_keeps_the_normal_prune_command(self):
        p = mkplan(pr_state="MERGED", closed_unmerged=True)
        self.assertTrue(p["allowed"])
        self.assertNotIn("--closed-unmerged", [x for c in cmds(p) for x in c])

    def test_problems_refuse_the_whole_plan_and_are_explained(self):
        p = mkplan(pr_state="CLOSED", closed_unmerged=True, tip_problems=["本機 tip 不在遠端", "有未提交內容"])
        self.assertFalse(p["allowed"])
        self.assertEqual(p["items"], [])
        self.assertIn("本機 tip 不在遠端", p["reason"])
        self.assertIn("有未提交內容", p["reason"])


class FakeGit:
    def __init__(self, local="aaa", remote="aaa", status="", remote_rc=0):
        self.local, self.remote, self.status, self.remote_rc = local, remote, status, remote_rc
        self.calls = []

    def __call__(self, cmd):
        self.calls.append(cmd)
        if "rev-parse" in cmd:
            return (0, self.local) if self.local else (128, "unknown revision")
        if "ls-remote" in cmd:
            return (self.remote_rc, f"{self.remote}\trefs/heads/feat/7-demo" if self.remote else "")
        if "status" in cmd:
            return 0, self.status
        return 1, "?"


class CheckClosedUnmergedTest(unittest.TestCase):
    def check(self, git, isdir=True):
        return cleanup.check_closed_unmerged("<ws>", "feat/7-demo", git, isdir=lambda p: isdir)

    def test_pushed_and_clean_has_no_problems(self):
        self.assertEqual(self.check(FakeGit()), [])

    def test_tip_missing_on_remote_is_a_problem(self):
        probs = self.check(FakeGit(remote=""))
        self.assertEqual(len(probs), 1)
        self.assertIn("遠端", probs[0])

    def test_remote_tip_different_from_local_is_a_problem(self):
        probs = self.check(FakeGit(local="bbb", remote="aaa"))
        self.assertTrue(any("遠端" in x for x in probs))

    def test_uncommitted_changes_are_a_problem(self):
        probs = self.check(FakeGit(status=" M a.py"))
        self.assertTrue(any("未提交" in x for x in probs))

    def test_unreachable_remote_refuses_instead_of_guessing(self):
        probs = self.check(FakeGit(remote_rc=128))
        self.assertTrue(any("遠端" in x for x in probs))

    def test_missing_local_branch_is_a_problem(self):
        self.assertTrue(self.check(FakeGit(local="")))

    def test_missing_worktree_directory_skips_the_status_check(self):
        g = FakeGit(status=" M a.py")
        self.assertEqual(self.check(g, isdir=False), [])
        self.assertFalse([c for c in g.calls if "status" in c])


def git(cwd, *a):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", *a], cwd=cwd, check=True,
                   capture_output=True, text=True)


class RealGitTest(unittest.TestCase):
    """用本機 bare 倉庫當遠端的真實 git；不連網路。"""

    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.ws = os.path.join(d.name, "p_ws")
        remote = os.path.join(d.name, "remote.git")
        os.makedirs(self.ws)
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
        src = os.path.join(self.ws, "src")
        subprocess.run(["git", "clone", "-q", remote, src], check=True, capture_output=True)
        git(src, "commit", "-q", "--allow-empty", "-m", "init")
        git(src, "push", "-q", "origin", "HEAD:main")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(os.path.dirname(self.wt))
        git(src, "worktree", "add", "-q", "-b", "feat/7-demo", self.wt)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "work")

    def check(self):
        return cleanup.check_closed_unmerged(self.ws, "feat/7-demo", cleanup._run)

    def test_unpushed_tip_is_refused(self):
        self.assertTrue([x for x in self.check() if "遠端" in x])

    def test_pushed_and_clean_is_allowed(self):
        git(self.wt, "push", "-q", "origin", "feat/7-demo")
        self.assertEqual(self.check(), [])

    def test_dirty_worktree_is_refused_even_when_pushed(self):
        git(self.wt, "push", "-q", "origin", "feat/7-demo")
        open(os.path.join(self.wt, "new.txt"), "w").write("x")
        self.assertTrue([x for x in self.check() if "未提交" in x])


class LegacyLocationTest(RealGitTest):
    """過渡期：worktree 還在舊位置 .worktree/<分支> 時，未提交內容檢查照樣有效。"""

    def setUp(self):
        super().setUp()
        src = os.path.join(self.ws, "src")
        git(src, "worktree", "remove", "--force", self.wt)
        self.wt = os.path.join(self.ws, ".worktree", "feat-7-demo")
        os.makedirs(os.path.dirname(self.wt))
        git(src, "branch", "-D", "feat/7-demo")
        git(src, "worktree", "add", "-q", "-b", "feat/7-demo", self.wt)
        git(self.wt, "commit", "-q", "--allow-empty", "-m", "work")

    def test_dirty_legacy_worktree_is_refused(self):
        git(self.wt, "push", "-q", "origin", "feat/7-demo")
        open(os.path.join(self.wt, "new.txt"), "w").write("x")
        self.assertTrue([x for x in self.check() if "未提交" in x])


if __name__ == "__main__":
    unittest.main()
