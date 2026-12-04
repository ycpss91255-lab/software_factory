"""rm 不得指向 worktree 根或含 .git 檔的目錄（#254）：移除 worktree 一律用 git worktree remove；換寫法也擋。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402


class RmWorktreeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.realpath(self.tmp)
        self.wt = os.path.join(self.ws, ".worktree", "feat-1-x")
        self.box = os.path.join(self.ws, ".box")
        for d in (self.wt, self.box, os.path.join(self.wt, "build"), os.path.join(self.wt, "nested", "deep"),
                  os.path.join(self.box, "other")):
            os.makedirs(d)
        with open(os.path.join(self.wt, ".git"), "w") as f:
            f.write("gitdir: /elsewhere/.git/worktrees/feat-1-x\n")
        with open(os.path.join(self.wt, "nested", ".git"), "w") as f:   # 內嵌的另一個 checkout
            f.write("gitdir: /elsewhere/.git/worktrees/nested\n")
        with open(os.path.join(self.wt, "a.txt"), "w") as f:
            f.write("x")
        os.symlink(self.wt, os.path.join(self.box, "link"))
        self.ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws}
        self.pol = policy.load()

    def d(self, cmd, role="builder", cwd=None):
        return policy.decide_command(self.pol, role, cmd, self.ctx, cwd or self.wt)

    def test_rm_of_worktree_root_denied_with_git_worktree_remove_hint(self):
        for cmd in (f"rm -rf {self.wt}", f"rm -rf {self.wt}/", f"rmdir {self.wt}", "rm -rf .", "rm -rf ./", "rm -r ../feat-1-x",
                    f"rm -rf {self.wt}/../feat-1-x", f"rm -rf -- {self.wt}", f"rm -fr '{self.wt}'", f'rm  -rf   "{self.wt}"',
                    f"FOO=1 rm -rf {self.wt}", f"cd {self.wt} && rm -rf .", f"bash -c 'rm -rf {self.wt}'",
                    f"rm -rf {self.box}/link/", f"rm -rf {self.box}/other {self.wt}"):
            for role in ("builder", "lead", "admin"):
                v, why = self.d(cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(v, "deny")
                    self.assertIn("git worktree remove", why)

    def test_rm_of_git_file_or_dir_containing_it_denied(self):
        for cmd in (f"rm {self.wt}/.git", f"rm -f {self.wt}/.git", "rm .git", f"rm -rf {self.wt}/nested",
                    "rm -rf nested", f"rm -rf {self.wt}/nested/", f"rm -rf {self.wt}/nested/.git",
                    f"rm -rf {self.wt}/nested/../nested"):
            v, why = self.d(cmd)
            with self.subTest(cmd=cmd):
                self.assertEqual(v, "deny")
                self.assertIn(".git", why)

    def test_ordinary_removals_inside_worktree_and_box_allowed(self):
        for cmd in (f"rm {self.wt}/a.txt", f"rm -rf {self.wt}/build", "rm a.txt", "rm -rf build",
                    f"rm -rf {self.box}/other", f"rmdir {self.wt}/nested/deep", f"rm -rf '{self.wt}/build'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "allow")

    def test_git_worktree_remove_still_allowed(self):
        self.assertEqual(self.d(f"git worktree remove {self.wt}", "lead")[0], "allow")


if __name__ == "__main__":
    unittest.main()
