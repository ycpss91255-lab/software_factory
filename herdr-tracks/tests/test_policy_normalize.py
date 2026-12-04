"""deny 規則換寫法也要擋（#254）：多餘空白、引號、全域旗標 -R、環境變數前綴、絕對路徑的 gh 不得繞過 deny。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "

# 都是「編輯內文」，原本的 deny 只認得標準寫法
BYPASS = [
    'gh "issue" edit 5 --body x',
    "gh 'pr' edit 3 --title x",
    "gh   issue    edit  5   --body   x",
    "gh\tissue\tedit 5 --body x",
    "gh -R o/r issue edit 5 --body x",
    "gh --repo o/r pr edit 3 --title x",
    "gh --repo=o/r pr edit 3 --title x",
    "env FOO=1 gh issue edit 5 --body x",
    "/usr/bin/gh issue edit 5 --body x",
    "'gh' issue edit 5 --body x",
    'gh issue edit 5 "--body" x',
    "gh issue comment 5 '--edit-last' -b x",
]
LEGIT = [
    "gh issue edit 5 --add-label bug",
    "gh  issue  edit 5 -R o/r --add-label 'needs info'",
    "gh issue comment 5 --body-file f.md",
]


class NormalizedDenyTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role="lead"):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_rewritten_edit_still_denied(self):
        for role in ("lead", "builder", "admin"):
            for cmd in BYPASS:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "deny")

    def test_legit_commands_not_blocked_by_normalization(self):
        for cmd in LEGIT:
            with self.subTest(cmd=cmd):
                self.assertNotEqual(self.d(cmd)[0], "deny")


if __name__ == "__main__":
    unittest.main()
