import os
import sys
import unittest

from test_app_worktree_scripts import AppCase


class AcceptFromAppTest(AppCase):
    def setUp(self):
        super().setUp()
        self.sh("git", "branch", "topic", cwd=self.src)
        self.linked = os.path.join(self.tmp, "linked")
        self.sh("git", "worktree", "add", "-q", "--detach", self.linked, "main", cwd=self.src)

    def accept(self, cwd):
        return self.sh(sys.executable, "-I", self.app("tools", "accept.py"), "--branch", "topic", "--base", "origin/main",
                       cwd=cwd, check=False).stdout

    def test_installed_accept_checks_the_worktree_it_is_run_from(self):
        out = self.accept(self.linked)
        self.assertNotIn("無法辨識 Git 工作樹", out)
        self.assertIn("通過：提交作者使用 noreply", out)

    def test_installed_accept_still_refuses_the_main_worktree(self):
        self.assertIn("不得在主工作樹執行驗收", self.accept(self.src))


if __name__ == "__main__":
    unittest.main()
