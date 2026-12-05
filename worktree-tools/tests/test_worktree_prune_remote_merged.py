"""#372：本機預設分支過期（未 pull）但遠端追蹤分支已含合併時，worktree-prune.sh 仍要判定已併入並刪除 worktree 與分支。"""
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

    def test_issue_mode_deletes_when_merged_into_origin_base_only(self):
        path = self.new_wt("feat/9-demo", issue="9")
        self.merge_on_remote("feat/9-demo")
        self.fetch()   # 只更新 origin/main；本機 main 未併入
        p = self.prune("--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertNotIn("尚未併入", p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/9-demo"))
        self.assertIn("已刪除", p.stdout)

    def test_branch_mode_deletes_when_merged_into_origin_base_only(self):
        path = self.new_wt("feat/9-b", issue="9")
        self.merge_on_remote("feat/9-b")
        self.fetch()
        p = self.prune("--branch", "feat/9-b")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/9-b"))

    def test_not_merged_anywhere_is_kept(self):   # 繞過測試：遠端也沒有合併時照樣保留
        path = self.new_wt("feat/9-c", issue="9")
        self.fetch()
        p = self.prune("--issue", "9")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("尚未併入", p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/9-c"))


if __name__ == "__main__":
    unittest.main()
