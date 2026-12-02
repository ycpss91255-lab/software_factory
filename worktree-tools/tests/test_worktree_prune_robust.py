"""#161：worktree 刪除穩健化——逾時不卡住、已消失的登記、唯讀物件、鎖定、不使用 rm、順序與記錄。"""
import os
import shutil
import stat
import subprocess
import time
import unittest

from helpers import git
from test_worktree_prune import PruneCase

HERE = os.path.dirname(os.path.abspath(__file__))
PRUNE_SH = os.path.join(HERE, "..", "scripts", "worktree-prune.sh")


class RobustTest(PruneCase):
    def _shim(self, body):
        """在 PATH 前面放一個假的 git／rm，用來模擬卡住或被誤用。回傳 env。"""
        d = os.path.join(self.root, "shim")
        os.makedirs(d, exist_ok=True)
        real_git = shutil.which("git")
        with open(os.path.join(d, "git"), "w", encoding="utf-8") as f:
            f.write(f"#!/usr/bin/env bash\n{body.replace('REAL', real_git)}\nexec {real_git} \"$@\"\n")
        os.chmod(os.path.join(d, "git"), 0o755)
        return {"PATH": d + os.pathsep + os.environ["PATH"]}

    def test_hanging_remove_times_out_and_keeps_worktree(self):
        path = self.new_wt("feat/h")
        self.merge_into_main("feat/h")
        env = self._shim('case "$*" in *"worktree remove"*) sleep 30;; esac')
        env["WT_TIMEOUT"] = "1"
        t0 = time.time()
        p = self.script("worktree-prune.sh", self.ws, env=env)
        self.assertLess(time.time() - t0, 15, "不應無限等待")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("逾時", p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertTrue(self.branch_exists("feat/h"))   # 沒刪成功就不刪分支

    def test_vanished_directory_registration_is_pruned_and_branch_deleted(self):
        path = self.new_wt("feat/v")
        self.merge_into_main("feat/v")
        shutil.rmtree(path)    # 目錄被人手動刪掉，登記還在
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(self.listed(path))
        self.assertFalse(self.branch_exists("feat/v"))
        self.assertIn("已刪除", p.stdout)

    def test_vanished_directory_with_unpushed_commit_keeps_branch(self):
        path = self.new_wt("feat/u", push=False)
        self.merge_into_main("feat/u", push=False)
        shutil.rmtree(path)
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(self.branch_exists("feat/u"))
        self.assertIn("未推送", p.stderr)

    def test_readonly_files_do_not_block_removal(self):
        path = self.new_wt("feat/r")
        self.merge_into_main("feat/r")
        ro = os.path.join(path, "ro_dir")
        os.makedirs(ro)
        f = os.path.join(ro, "x.txt")
        with open(f, "w", encoding="utf-8") as fh:
            fh.write("x")
        git(path, "add", "ro_dir/x.txt")
        git(path, "commit", "-q", "-m", "ro")
        git(path, "push", "-q", "origin", "feat/r")
        git(self.src, "merge", "-q", "--no-ff", "-m", "m2", "feat/r")
        git(self.src, "push", "-q", "origin", "main")
        ignored = os.path.join(path, "build")   # 未追蹤的唯讀產物（.gitignore 之外會算未提交，這裡用 info/exclude）
        os.makedirs(ignored)
        with open(os.path.join(ignored, "o.bin"), "w", encoding="utf-8") as fh:
            fh.write("o")
        exclude = git(path, "rev-parse", "--path-format=absolute", "--git-path", "info/exclude").stdout.strip()
        os.makedirs(os.path.dirname(exclude), exist_ok=True)
        with open(exclude, "a", encoding="utf-8") as fh:
            fh.write("build/\n")
        os.chmod(os.path.join(ignored, "o.bin"), stat.S_IRUSR)
        os.chmod(ignored, stat.S_IRUSR | stat.S_IXUSR)
        try:
            p = self.prune()
        finally:
            if os.path.exists(ignored):
                os.chmod(ignored, stat.S_IRWXU)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertFalse(os.path.exists(path), p.stderr)
        self.assertFalse(self.branch_exists("feat/r"))

    def test_locked_worktree_is_kept_with_reason(self):
        path = self.new_wt("feat/l")
        self.merge_into_main("feat/l")
        git(self.src, "worktree", "lock", "--reason", "busy", path)
        p = self.prune()
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(path))
        self.assertIn("鎖定", p.stderr)
        self.assertTrue(self.branch_exists("feat/l"))

    def test_script_never_uses_rm_or_interactive_prompts(self):
        with open(PRUNE_SH, encoding="utf-8") as f:
            text = f.read()
        code = "\n".join(l for l in text.splitlines() if not l.lstrip().startswith("#"))
        self.assertNotRegex(code, r"(?<![\w-])rm\s+-[a-z]*i")
        self.assertNotIn("read -p", code)
        self.assertIn("GIT_TERMINAL_PROMPT=0", code)

    def test_summary_line_reports_kept_reasons(self):
        path = self.new_wt("feat/s")
        self.merge_into_main("feat/s")
        with open(os.path.join(path, "dirty.txt"), "w", encoding="utf-8") as f:
            f.write("wip\n")
        p = self.prune()
        self.assertIn("保留 1 個", p.stdout)
        self.assertIn("未提交", p.stderr)


if __name__ == "__main__":
    unittest.main()
