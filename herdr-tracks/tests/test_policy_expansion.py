"""shell 展開不得繞過 rm 與 herdr 的範圍檢查（#254）：變數、~+、大括號、萬用字元展開後可能指向 worktree 根或 .git。"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402


class ExpansionTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.ws = os.path.realpath(self.tmp)
        self.wt = os.path.join(self.ws, "worktree", "254", "x")
        self.box = os.path.join(self.ws, ".box")
        for d in (self.wt, self.box, os.path.join(self.wt, "build"), os.path.join(self.wt, "docs")):
            os.makedirs(d)
        with open(os.path.join(self.wt, ".git"), "w") as f:
            f.write("gitdir: /elsewhere/.git/worktrees/x\n")
        with open(os.path.join(self.wt, "a.txt"), "w") as f:
            f.write("x")
        self.ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws, "issue": "254", "herdr_ids": ["w4:pA"]}
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, self.ctx, self.wt)

    def test_rm_with_variable_tilde_or_brace_expansion_denied(self):
        for cmd in ('rm -rf "$PWD"', "rm -rf ${PWD}", "rm -rf $PWD", "rm -rf ~+", "rm -rf ~-", "rm -rf ~root", "rm -rf $HOME",
                    "rm -rf {.gi,x}t", "rm -rf .{git,x}", "rm -rf $OLDPWD/build", f"rm -rf {self.wt}/$X"):
            for role in ("builder", "lead"):
                with self.subTest(cmd=cmd, role=role):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_rm_with_glob_that_reaches_git_denied(self):
        for cmd in ("rm -rf .*", "rm -rf .g*", "rm -rf .gi?", "rm -rf .[g]it", f"rm -rf {self.wt}/.*", "rm -rf ./.g*"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "deny")

    def test_rm_with_harmless_glob_allowed(self):
        for cmd in ("rm -rf *", "rm -f *.txt", "rm -rf bui*", f"rm -rf {self.wt}/doc?", "rm -rf nomatch*"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "allow")

    def test_herdr_target_from_variable_denied(self):
        for cmd in ("herdr tab close i254 $X", "herdr tab close $TAB", "herdr pane close ${PANE}"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "deny")

    def test_herdr_text_argument_with_dollar_not_a_target(self):
        self.assertEqual(self.d("herdr agent prompt i254-claude-lead 'check $HOME later'")[0], "allow")


if __name__ == "__main__":
    unittest.main()
