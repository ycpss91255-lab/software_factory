"""新的 deny 不得誤擋合法用法（#254）：只擋真正的 gh issue create、pr close、issue close、pr merge 與以欄位旗標關閉，
指令文字只是提到它們（commit 訊息、grep、echo）或是唯讀查詢（state=closed 的查詢字串、檢查是否已合併）不受影響。"""
import os
import sys
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws"}
TOK = "GH_TOKEN=$(gh auth token --user a) "
MENTIONS = [
    'git commit -m "docs: gh issue create is for admin only (#254)"',
    "git commit -m 'docs: gh pr close and gh issue close are admin only (#254)'",
    'git commit -m "docs: agents never run gh pr merge (#254)"',
    "grep -n 'gh pr close' skill/references/rules.md",
    "grep -rn 'gh pr merge' .",
    'echo "gh issue close later"',
]
QUERIES = [
    'gh api "repos/o/r/issues?state=closed"',
    "gh api repos/o/r/issues?state=closed",
    "gh api repos/o/r/pulls/5/merge",
    "gh api repos/o/r/pulls?state=closed --jq length",
    "gh issue list --state closed",
    "gh pr list --state closed --limit 5",
    "gh pr view 5 --json state,mergedAt",
]
STILL_DENIED = [
    "gh api repos/o/r/issues/5 -f state=closed",
    "gh api repos/o/r/issues/5 -fstate=closed",
    "gh api repos/o/r/issues/5 -F state=closed",
    "gh api repos/o/r/issues/5 --field state=closed",
    "gh api repos/o/r/issues/5 --raw-field state=closed",
    "gh api repos/o/r/issues/5 --raw-field=state=closed",
    "gh api repos/o/r/issues/5 -f 'state=closed'",
    "gh api repos/o/r/issues/5 -f state=\"closed\"",
]


class NoFalseBlockTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role):
        return policy.decide_command(self.pol, role, TOK + cmd, CTX, CTX["worktree"])

    def test_mentions_in_messages_and_searches_not_denied(self):
        for role in ("builder", "lead", "tester", "reviewer"):
            for cmd in MENTIONS:
                if role == "builder" and cmd.startswith("git commit"):
                    continue   # builder 的 commit 改經 commit_tdd.py（#303）；同一訊息由 lead、tester 確認不被誤擋
                with self.subTest(role=role, cmd=cmd):
                    self.assertNotEqual(self.d(cmd, role)[0], "deny")

    def test_read_only_queries_with_closed_or_merge_words_allowed(self):
        for role in ("builder", "lead", "tester", "reviewer"):
            for cmd in QUERIES:
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(self.d(cmd, role)[0], "allow")

    def test_field_flag_forms_still_denied_with_close_reason(self):
        for role in ("builder", "lead"):
            for cmd in STILL_DENIED:
                v, why = self.d(cmd, role)
                with self.subTest(role=role, cmd=cmd):
                    self.assertEqual(v, "deny")
                    self.assertIn("關閉", why)


if __name__ == "__main__":
    unittest.main()
