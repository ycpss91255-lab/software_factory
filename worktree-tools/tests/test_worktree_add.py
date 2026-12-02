import os
import stat
import unittest

from helpers import WsCase, git


class WorktreeAddTest(WsCase):
    def test_plain_branch(self):
        p = self.script("worktree-add.sh", self.ws, "fix-42")
        self.assertEqual(p.returncode, 0, p.stderr)
        path = os.path.join(self.ws, ".worktree", "fix-42")
        self.assertEqual(p.stdout.strip(), path)
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "fix-42")
        self.assertIn(os.path.realpath(path), [os.path.realpath(w) for w in self.worktrees()])

    def test_slash_becomes_dash(self):
        p = self.script("worktree-add.sh", self.ws, "feat/89-workflow")
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, ".worktree", "feat-89-workflow")))
        path = os.path.join(self.ws, ".worktree", "feat-89-workflow")
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/89-workflow")

    def test_based_on_latest_main(self):
        self.commit(self.src, "SECOND", "second")
        git(self.src, "push", "-q", "origin", "main")
        p = self.script("worktree-add.sh", self.ws, "fix-1")
        self.assertEqual(p.returncode, 0, p.stderr)
        path = os.path.join(self.ws, ".worktree", "fix-1")
        self.assertEqual(git(path, "rev-parse", "HEAD").stdout, git(self.src, "rev-parse", "main").stdout)

    def test_dir_name_conflict_exits_nonzero(self):
        self.assertEqual(self.script("worktree-add.sh", self.ws, "feat/foo").returncode, 0)
        p = self.script("worktree-add.sh", self.ws, "feat-foo")
        self.assertEqual(p.returncode, 2)
        self.assertIn("衝突", p.stderr)
        self.assertEqual(len(self.worktrees()), 2)  # src ＋ 第一個，沒有多出第三個

    def test_local_main_behind_remote_aborts(self):
        self.advance_remote()
        p = self.script("worktree-add.sh", self.ws, "fix-2")
        self.assertEqual(p.returncode, 3)
        self.assertIn("落後", p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".worktree", "fix-2")))

    def test_dir_name_overridable(self):
        p = self.script("worktree-add.sh", self.ws, "fix-9", env={"WT_DIR_NAME": "wt"})
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue(os.path.isdir(os.path.join(self.ws, "wt", "fix-9")))
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".worktree", "fix-9")))

    def test_missing_args(self):
        self.assertEqual(self.script("worktree-add.sh").returncode, 1)

    def test_ws_without_src(self):
        os.makedirs(os.path.join(self.root, "empty_ws"))
        p = self.script("worktree-add.sh", os.path.join(self.root, "empty_ws"), "x")
        self.assertEqual(p.returncode, 1)


class WorktreeAddPrTest(WsCase):
    def _fake_gh(self):
        """假的 gh：pr view 回傳 head 分支名；pr checkout 在目前目錄建立並切到該分支。"""
        d = os.path.join(self.root, "bin")
        os.makedirs(d)
        gh = os.path.join(d, "gh")
        with open(gh, "w", encoding="utf-8") as f:
            f.write('#!/bin/sh\n'
                    'case "$1 $2" in\n'
                    '  "pr view") echo "feat/from-pr";;\n'
                    '  "pr checkout") git checkout -q -b feat/from-pr;;\n'
                    'esac\n')
        os.chmod(gh, os.stat(gh).st_mode | stat.S_IEXEC)
        return d

    def test_pr_checkout_uses_branch_name_for_dir(self):
        env = {"PATH": self._fake_gh() + os.pathsep + os.environ["PATH"], "GH_TOKEN": "dummy"}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 0, p.stderr)
        path = os.path.join(self.ws, ".worktree", "feat-from-pr")
        self.assertTrue(os.path.isdir(path))
        self.assertEqual(git(path, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip(), "feat/from-pr")

    def test_pr_requires_explicit_token(self):
        env = {"PATH": self._fake_gh() + os.pathsep + os.environ["PATH"], "GH_TOKEN": ""}
        p = self.script("worktree-add.sh", self.ws, "--pr", "7", env=env)
        self.assertEqual(p.returncode, 1)
        self.assertIn("GH_TOKEN", p.stderr)


if __name__ == "__main__":
    unittest.main()
