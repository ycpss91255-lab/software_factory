"""政策明確禁止 git -c user.* 與 .box 下自製腳本（#222）：政策不得因預設 builder 身分而放寬。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
CWD = CTX["worktree"]


class PolicyDenyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="builder"):
        return policy.decide_command(self.pol, role, cmd, CTX, CWD)

    def test_plain_add_and_commit_allowed_for_lead_builder_uses_script(self):
        self.assertEqual(self.d("git add a.py && git commit -m x", "lead")[0], "allow")
        v, why = self.d("git add a.py && git commit -m x")   # builder 的 commit 改經 commit_tdd.py（#303）
        self.assertEqual(v, "deny")
        self.assertIn("commit_tdd.py", why)

    def test_git_dash_c_user_denied_for_every_role(self):
        for role in ("builder", "lead", "tester", "admin"):
            for cmd in ("git -c user.name=x commit -m y",
                        "git -c user.email=a@users.noreply.github.com commit -m y",
                        "git add a && git -c user.name=x -c user.email=a@b.c commit -m y"):
                v, why = self.d(cmd, role)
                self.assertEqual(v, "deny", (role, cmd))
                self.assertIn("user", why)

    def test_box_scripts_denied(self):
        for cmd in ("python3 .box/mk.py", "python3 -I /w/demo_ws/.box/mk.py", "bash .box/x.sh", "sh ./.box/x.sh",
                    "./.box/x.py", "git add a && python3 .box/batch_commit.py"):
            v, why = self.d(cmd)
            self.assertEqual(v, "deny", cmd)
            self.assertIn(".box", why)

    def test_other_scripts_not_newly_denied(self):
        self.assertNotEqual(self.d("python3 tools/foo.py")[0], "deny")


if __name__ == "__main__":
    unittest.main()
