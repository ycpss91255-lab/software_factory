"""#238：worktree-prune.sh 的新佈局 <ws>/worktree/<issue>/<slug>、舊佈局相容、整組（--issue）清理、空的 issue 資料夾移除。"""
import os
import re
import unittest

from helpers import SCRIPTS, git
from test_worktree_prune import PruneCase


class PruneLayoutTest(PruneCase):
    def test_new_layout_merged_tree_removed_and_empty_issue_dir_removed(self):
        path = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "238")), "空的 issue 資料夾要移除")
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree")), "worktree 根目錄本身不動")
        self.assertFalse(self.branch_exists("feat/238-a"))

    def test_issue_dir_kept_while_other_tree_remains(self):
        a = self.new_wt("feat/238-a", issue="238")
        b = self.new_wt("feat/238-b", issue="238")
        self.merge_into_main("feat/238-a")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.isdir(b))
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "238")))

    def test_issue_dir_with_stray_file_is_not_removed(self):
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        stray = os.path.join(self.ws, "worktree", "238", "notes.txt")
        with open(stray, "w", encoding="utf-8") as f:
            f.write("keep\n")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.exists(stray), "非空資料夾不得移除（不遞迴刪除）")

    def test_legacy_tree_still_cleaned(self):
        path = self.new_wt("feat/238-old", legacy=True)
        self.assertEqual(path, os.path.join(self.ws, ".worktree", "feat-238-old"))
        self.merge_into_main("feat/238-old")
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path))
        self.assertFalse(self.branch_exists("feat/238-old"))

    def test_branch_option_finds_tree_in_either_layout(self):
        new = self.new_wt("feat/238-n", issue="238")
        old = self.new_wt("feat/238-o", legacy=True)
        self.merge_into_main("feat/238-n")
        self.merge_into_main("feat/238-o")
        self.assertEqual(self.prune("--branch", "feat/238-o").returncode, 0)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.isdir(new))
        self.assertEqual(self.prune("--branch", "feat/238-n").returncode, 0)
        self.assertFalse(os.path.exists(new))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "238")))

    def test_issue_option_cleans_whole_folder_and_legacy_of_same_issue(self):
        a = self.new_wt("feat/238-a", issue="238")
        b = self.new_wt("fix/238-b", issue="238")
        old = self.new_wt("feat/238-old", legacy=True)
        other = self.new_wt("feat/239-x", issue="239")
        for br in ("feat/238-a", "fix/238-b", "feat/238-old", "feat/239-x"):
            self.merge_into_main(br)
        p = self.prune("--issue", "238")
        self.assertEqual(p.returncode, 0, p.stderr)
        for gone in (a, b, old, os.path.join(self.ws, "worktree", "238")):
            self.assertFalse(os.path.exists(gone), gone)
        self.assertTrue(os.path.isdir(other), "其他 issue 不受影響")
        self.assertIn("刪除 3 個", p.stdout)

    def test_issue_option_does_not_match_longer_number_in_legacy(self):
        old = self.new_wt("feat/2380-x", legacy=True)
        self.merge_into_main("feat/2380-x")
        p = self.prune("--issue", "238")
        self.assertNotEqual(p.returncode, 0)
        self.assertTrue(os.path.isdir(old))

    def test_issue_option_keeps_unmerged_tree_and_folder(self):
        a = self.new_wt("feat/238-a", issue="238")
        b = self.new_wt("feat/238-b", issue="238")
        self.merge_into_main("feat/238-a")
        p = self.prune("--issue", "238")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(a))
        self.assertTrue(os.path.isdir(b))
        self.assertIn("尚未併入", p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "238")))

    def test_issue_option_keeps_dirty_tree(self):
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        with open(os.path.join(a, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        p = self.prune("--issue", "238")
        self.assertTrue(os.path.isdir(a))
        self.assertIn("未提交", p.stderr)

    def test_issue_option_dry_run_changes_nothing(self):
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        before = self.worktrees()
        p = self.prune("--issue", "238", "--dry-run")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("feat/238-a", p.stdout)
        self.assertTrue(os.path.isdir(a))
        self.assertEqual(self.worktrees(), before)

    def test_issue_option_unknown_issue_fails(self):
        p = self.prune("--issue", "999")
        self.assertEqual(p.returncode, 1)
        self.assertIn("找不到", p.stderr)

    def test_issue_and_branch_are_mutually_exclusive(self):
        self.assertEqual(self.prune("--issue", "238", "--branch", "feat/238-a").returncode, 1)

    def test_issue_option_rejects_path_like_value(self):
        for bad in ("../x", "a/b", ""):
            self.assertEqual(self.prune("--issue", bad).returncode, 1, bad)

    def test_vanished_new_layout_directory_also_removes_empty_issue_dir(self):
        import shutil
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        shutil.rmtree(a)
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "238")))

    def test_issue_option_removes_detached_verification_tree_and_folder(self):
        """tester 的拋棄式驗證 worktree（detached）也在 issue 資料夾裡，整組清理要一起處理。"""
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        verify = os.path.join(self.ws, "worktree", "238", "verify")
        git(self.src, "worktree", "add", "-q", "--detach", verify, "main")
        p = self.prune("--issue", "238")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(verify))
        self.assertFalse(self.listed(verify))
        self.assertFalse(os.path.exists(os.path.join(self.ws, "worktree", "238")))
        self.assertIn("刪除 2 個", p.stdout)

    def test_detached_tree_with_changes_or_unpushed_commits_is_kept(self):
        a = self.new_wt("feat/238-a", issue="238")
        self.merge_into_main("feat/238-a")
        dirty = os.path.join(self.ws, "worktree", "238", "dirty")
        git(self.src, "worktree", "add", "-q", "--detach", dirty, "main")
        with open(os.path.join(dirty, "x.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        ahead = os.path.join(self.ws, "worktree", "238", "ahead")
        git(self.src, "worktree", "add", "-q", "--detach", ahead, "main")
        self.commit(ahead, "y", "unpushed")
        p = self.prune("--issue", "238")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(dirty))
        self.assertTrue(os.path.isdir(ahead))
        self.assertIn("未提交", p.stderr)
        self.assertIn("未推送", p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "worktree", "238")))

    def test_detached_tree_is_ignored_without_issue_option(self):
        verify = os.path.join(self.ws, "worktree", "238", "verify")
        os.makedirs(os.path.dirname(verify))
        git(self.src, "worktree", "add", "-q", "--detach", verify, "main")
        self.assertEqual(self.prune().returncode, 0)
        self.assertTrue(os.path.isdir(verify))

    def test_legacy_trees_are_marked_in_output(self):
        old = self.new_wt("feat/238-old", legacy=True)
        new = self.new_wt("feat/238-new", issue="238")
        self.merge_into_main("feat/238-old")
        self.merge_into_main("feat/238-new")
        dry = self.prune("--dry-run")
        legacy_lines = [l for l in dry.stdout.splitlines() if old in l]
        new_lines = [l for l in dry.stdout.splitlines() if new in l]
        self.assertTrue(legacy_lines and all("舊結構" in l for l in legacy_lines), dry.stdout)
        self.assertTrue(new_lines and not any("舊結構" in l for l in new_lines), dry.stdout)
        done = self.prune()
        self.assertTrue([l for l in done.stdout.splitlines() if l.startswith("已刪除：") and old in l and "舊結構" in l], done.stdout)

    def test_legacy_kept_warning_is_marked_too(self):
        old = self.new_wt("feat/238-old", legacy=True)
        self.merge_into_main("feat/238-old")
        with open(os.path.join(old, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        p = self.prune()
        self.assertIn("舊結構", p.stderr)

    def test_script_has_no_recursive_rm(self):
        with open(os.path.join(SCRIPTS, "worktree-prune.sh"), encoding="utf-8") as f:
            code = "\n".join(l for l in f.read().splitlines() if not l.lstrip().startswith("#"))
        self.assertIsNone(re.search(r"(?<![\w-])rm\s+-[a-zA-Z]*[rR]", code), "不得使用 rm -r／rm -rf")


if __name__ == "__main__":
    unittest.main()
