"""清理的整合測試（實作後補上，非先紅後綠）：用臨時 git repo 與真的 worktree-prune.sh，
herdr 全部用空清單，不碰任何真實 herdr 工作區。"""
import os
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import cleanup  # noqa: E402

PRUNE = os.path.abspath(os.path.join(HERE, "..", "..", "worktree-tools", "scripts", "worktree-prune.sh"))
GIT = ["git", "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", "-c", "commit.gpgsign=false"]


def git(cwd, *a):
    subprocess.run([*GIT, *a], cwd=cwd, check=True, capture_output=True)


def make_ws(tmp):
    ws = os.path.join(tmp, "demo_ws")
    src = os.path.join(ws, "src")
    bare = os.path.join(tmp, "remote.git")
    os.makedirs(src)
    subprocess.run(["git", "init", "-q", "--bare", "-b", "main", bare], check=True)
    subprocess.run(["git", "init", "-q", "-b", "main", src], check=True)
    git(src, "remote", "add", "origin", bare)
    git(src, "commit", "--allow-empty", "-m", "init")
    git(src, "push", "-q", "origin", "main")
    git(src, "remote", "set-head", "origin", "main")   # 真實 clone 會有 origin/HEAD；預設分支不再寫死（#185）
    return ws, src


@unittest.skipUnless(os.path.exists(PRUNE), "需要 worktree-tools")
class CleanupIntegrationTest(unittest.TestCase):
    def test_merged_worktree_removed_and_comment_is_relative(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, src = make_ws(tmp)
            wt = os.path.join(ws, ".worktree", "feat-7-demo")
            git(src, "worktree", "add", "-q", "-b", "feat/7-demo", wt, "main")
            git(wt, "commit", "--allow-empty", "-m", "work")
            git(wt, "push", "-q", "origin", "feat/7-demo")
            git(src, "merge", "-q", "--no-ff", "feat/7-demo", "-m", "merge")
            git(src, "push", "-q", "origin", "main")
            p = cleanup.plan(7, "MERGED", [], [], ws, "feat/7-demo", PRUNE)
            dry = cleanup.execute(p, cleanup._run, dry_run=True)
            self.assertTrue(os.path.isdir(wt))                        # dry-run 不動
            self.assertIn("將刪除", dry["results"][0]["output"])
            res = cleanup.execute(p, cleanup._run, dry_run=False)
            self.assertFalse(os.path.exists(wt))
            body = cleanup.render_comment(7, 12, "abc1234", res, ws)
            self.assertNotIn(tmp, body)                               # 沒有絕對路徑
            self.assertIn(".worktree/feat-7-demo", body)

    def test_uncommitted_worktree_is_kept_and_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws, src = make_ws(tmp)
            wt = os.path.join(ws, ".worktree", "feat-7-demo")
            git(src, "worktree", "add", "-q", "-b", "feat/7-demo", wt, "main")
            git(src, "merge", "-q", "--no-ff", "feat/7-demo", "-m", "merge")
            git(src, "push", "-q", "origin", "main")
            with open(os.path.join(wt, "dirty.txt"), "w") as f:
                f.write("x")
            p = cleanup.plan(7, "MERGED", [], [], ws, "feat/7-demo", PRUNE)
            res = cleanup.execute(p, cleanup._run, dry_run=False)
            self.assertTrue(os.path.isdir(wt))                        # 有未提交變更不刪
            body = cleanup.render_comment(7, 12, "abc1234", res, ws)
            self.assertIn("未提交變更", body)
            self.assertNotIn(tmp, body)


if __name__ == "__main__":
    unittest.main()
