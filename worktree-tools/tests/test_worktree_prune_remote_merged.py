"""#372：worktree-prune.sh 只以本機預設分支判定已併入，不刪只併入 origin/<預設分支> 的分支，也不用 branch -D。
本機預設分支的快轉由 cleanup.py 在確認 forge 合併後負責（git merge --ff-only）。"""
import os
import unittest

from helpers import run, git
from test_worktree_prune import PruneCase


class PruneRemoteMergedTest(PruneCase):
    def merge_on_remote(self, branch):
        """另一個 clone 以 merge commit 合併分支並推送（模擬 forge 合併 PR）；src 的本機 main 保持過期。"""
        other = os.path.join(self.root, "forge")
        run(["git", "clone", "-q", self.remote, other])
        git(other, "merge", "-q", "--no-ff", "-m", f"merge {branch}", f"origin/{branch}")
        git(other, "push", "-q", "origin", "HEAD:main")

    def fetch(self):
        git(self.src, "fetch", "-q", "origin", "+refs/heads/main:refs/remotes/origin/main")

    def test_merged_only_into_origin_base_is_kept(self):   # 繞過測試：不以 origin/<base> 判定、不用 -D
        path = self.new_wt("feat/9-demo", issue="9")
        self.merge_on_remote("feat/9-demo")
        self.fetch()   # 只更新 origin/main；本機 main 未快轉
        p = self.prune("--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("尚未併入", p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/9-demo"))

    def test_after_fast_forward_merged_branch_is_deleted_with_d(self):
        path = self.new_wt("feat/9-b", issue="9")
        self.merge_on_remote("feat/9-b")
        self.fetch()
        git(self.src, "merge", "-q", "--ff-only", "refs/remotes/origin/main")   # cleanup.py 的快轉
        p = self.prune("--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/9-b"))
        self.assertNotIn("刪除本機分支", p.stderr)

    def test_not_merged_anywhere_is_kept(self):
        path = self.new_wt("feat/9-c", issue="9")
        self.fetch()
        p = self.prune("--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("尚未併入", p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/9-c"))


if __name__ == "__main__":
    unittest.main()
