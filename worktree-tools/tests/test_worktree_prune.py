import os
import unittest

from helpers import WsCase, git


class PruneCase(WsCase):
    def new_wt(self, branch, push=True, change=True, issue=None, legacy=False):
        """在新佈局 <ws>/worktree/<issue>/<slug> 開 worktree（legacy=True 則用舊的 .worktree/<分支>），
        在裡面提交一個檔案；push=True 時推到 origin。"""
        slug = branch.split("/", 1)[-1]
        path = self.make_tree(branch, issue=issue if issue is not None else "1", slug=slug, legacy=legacy)
        if change:
            self.commit(path, f"f-{branch.replace('/', '-')}", "x")
        if push:
            git(path, "push", "-q", "origin", branch)
        return path

    def merge_into_main(self, branch, push=True):
        git(self.src, "merge", "-q", "--no-ff", "-m", f"merge {branch}", branch)
        if push:
            git(self.src, "push", "-q", "origin", "main")

    def prune(self, *args):
        return self.script("worktree-prune.sh", self.ws, *args)

    def branch_exists(self, b):
        return git(self.src, "show-ref", "--verify", "--quiet", f"refs/heads/{b}", check=False).returncode == 0

    def listed(self, path):
        return os.path.realpath(path) in [os.path.realpath(w) for w in self.worktrees()]


class PruneTest(PruneCase):
    def test_merged_worktree_removed(self):
        path = self.new_wt("feat/a")
        self.merge_into_main("feat/a")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/a"))
        self.assertFalse(self.listed(path))

    def test_unmerged_kept(self):
        path = self.new_wt("feat/b")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/b"))

    def test_uncommitted_changes_kept_with_warning(self):
        path = self.new_wt("feat/c")
        self.merge_into_main("feat/c")
        with open(os.path.join(path, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertIn("未提交", p.stderr)
        self.assertTrue(self.branch_exists("feat/c"))

    def test_unpushed_commits_kept_with_warning(self):
        path = self.new_wt("feat/d", push=False)
        self.merge_into_main("feat/d", push=False)  # 只併入本機 main，沒有任何遠端含有這些提交
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertIn("未推送", p.stderr)

    def test_dry_run_changes_nothing(self):
        path = self.new_wt("feat/e")
        self.merge_into_main("feat/e")
        before = self.worktrees()
        p = self.prune("--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("feat/e", p.stdout)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/e"))
        self.assertEqual(self.worktrees(), before)

    def test_closed_unmerged_needs_explicit_flag(self):
        path = self.new_wt("feat/f")  # 已推送、未併入 main，模擬 PR 關閉未合併
        p = self.prune("--branch", "feat/f")
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(os.path.isdir(path))
        p = self.prune("--branch", "feat/f", "--closed-unmerged")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/f"))

    def test_closed_unmerged_still_refuses_dirty(self):
        path = self.new_wt("feat/g")
        with open(os.path.join(path, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        p = self.prune("--branch", "feat/g", "--closed-unmerged")
        self.assertTrue(os.path.isdir(path))
        self.assertIn("未提交", p.stderr)

    def test_src_and_main_never_touched(self):
        self.new_wt("feat/h")
        self.merge_into_main("feat/h")
        self.prune()
        self.assertTrue(os.path.isdir(self.src))
        self.assertTrue(self.branch_exists("main"))

    def test_worktree_outside_managed_dir_untouched(self):
        outside = os.path.join(self.root, "elsewhere")
        git(self.src, "worktree", "add", "-q", "-b", "feat/out", outside, "main")
        self.commit(outside, "o", "x")
        git(outside, "push", "-q", "origin", "feat/out")
        self.merge_into_main("feat/out")
        self.prune()
        self.assertTrue(os.path.isdir(outside))
        self.assertTrue(self.branch_exists("feat/out"))

    def test_dir_name_overridable(self):
        env = {"WT_DIR_NAME": "wt"}   # 只覆寫舊佈局的目錄名（過渡期相容）
        path = os.path.join(self.ws, "wt", "feat-o")
        os.makedirs(os.path.dirname(path))
        git(self.src, "worktree", "add", "-q", "-b", "feat/o", path, "main")
        self.commit(path, "o", "x")
        git(path, "push", "-q", "origin", "feat/o")
        self.merge_into_main("feat/o")
        self.assertEqual(self.prune().returncode, 0)
        self.assertTrue(os.path.isdir(path))  # 預設目錄名不符，不處理
        p = self.script("worktree-prune.sh", self.ws, env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))

    def test_missing_args(self):
        self.assertEqual(self.script("worktree-prune.sh").returncode, 1)


if __name__ == "__main__":
    unittest.main()
