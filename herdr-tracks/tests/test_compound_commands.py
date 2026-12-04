"""複合指令與多段落指令的核准判定（#222）：逐段判斷，任一段未涵蓋就整體上報；不得只檢查截斷後的前綴。
全部以假畫面與政策判定測試，不連真實 herdr。builder 的 commit 自 #303 起改經 commit_tdd.py，
這裡以仍可直接 git commit 的 lead 驗證逐段判斷（builder 的拒絕見 test_policy_commit_script.py）。"""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import approvals  # noqa: E402
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws",
       "skill": "/s/skill", "config_dir": "/c"}
CWD = CTX["worktree"]
ROLE = "lead"

CODEX_SCREEN = """Would you like to run the following command?

  $ {cmd}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `x` (p)
  3. No, and tell Codex what to do differently (esc)
"""

MULTI = 'git add a.py && git commit -m "subject line\n\nRed: abc1234" && git push origin agent'


class PromptReadsWholeCommandTest(unittest.TestCase):
    """畫面上的指令含空行（多段落 commit 訊息）時，必須讀到選項行為止，不得在第一個空行截斷。"""

    def screen(self, cmd):
        return CODEX_SCREEN.format(cmd=cmd.replace("\n\n", "\n\n  "))

    def test_blank_line_inside_command_is_kept(self):
        p = approvals.parse_prompt(self.screen(MULTI))
        self.assertEqual(p["type"], "command")
        self.assertIn("git push origin agent", p["command"])
        self.assertIn("Red: abc1234", p["command"])

    def test_hidden_push_after_blank_line_is_rejected(self):
        pol = policy.load()
        p = approvals.parse_prompt(self.screen(MULTI))
        v, why = approvals.decide(pol, ROLE, p, CTX, CWD)
        self.assertEqual(v, "reject")
        self.assertIn("push", why)

    def test_unbalanced_quote_rejected_not_escalated(self):
        # #305：引號不平衡無法判定，非重大 → 送 esc 讓 agent 以完整寫法重試，不交給人
        pol = policy.load()
        v, _ = approvals.decide(pol, ROLE, {"type": "command", "command": 'git commit -m "abc'}, CTX, CWD)
        self.assertEqual(v, "reject")

    def test_plain_multi_paragraph_message_is_approved(self):
        pol = policy.load()
        cmd = 'git add a.py && git commit -m "subject line\n\nRed: abc1234"'
        p = approvals.parse_prompt(self.screen(cmd))
        self.assertEqual(approvals.decide(pol, ROLE, p, CTX, CWD)[0], "approve")


class CompoundCommandTest(unittest.TestCase):
    """git add <paths> && git commit … 這類複合指令逐段判斷（#222）。"""

    def setUp(self):
        self.pol = policy.load()

    def d(self, cmd, role=None):
        role = role or ROLE
        return policy.decide_command(self.pol, role, cmd, CTX, CWD)

    def test_add_then_commit_allowed(self):
        self.assertEqual(self.d('git add a.py b.py && git commit -m "x"')[0], "allow")

    def test_any_uncovered_segment_escalates_whole(self):
        self.assertEqual(self.d("git add a.py && curl -sI https://example.com && git commit -m x")[0], "uncovered")

    def test_deny_segment_wins_over_allowed_ones(self):
        self.assertEqual(self.d("git add a.py && git commit -m x && git push origin main")[0], "deny")

    def test_cd_into_worktree_allowed(self):
        self.assertEqual(self.d(f"cd {CWD} && git add a.py && git commit -m x")[0], "allow")

    def test_cd_outside_worktree_not_allowed(self):
        self.assertNotEqual(self.d("cd /w/demo_ws/src && git add a.py && git commit -m x")[0], "allow")
        self.assertNotEqual(self.d("cd /etc && git status")[0], "allow")

    def test_quoted_heredoc_message_allowed(self):
        cmd = "git add a.py && git commit -F - <<'EOF'\nsubject\n\nRed: abc\nEOF"
        self.assertEqual(self.d(cmd)[0], "allow")

    def test_claude_style_heredoc_substitution_allowed(self):
        cmd = 'git add a.py && git commit -m "$(cat <<\'EOF\'\nsubject\n\nbody\nEOF\n)"'
        self.assertEqual(self.d(cmd)[0], "allow")

    def test_heredoc_body_cannot_hide_commands_after_it(self):
        cmd = "git commit -F - <<'EOF'\nsubject\nEOF\ngit push origin agent"
        self.assertEqual(self.d(cmd)[0], "deny")

    def test_command_substitution_in_message_not_allowed(self):
        self.assertNotEqual(self.d('git commit -m "$(rm -rf x)"')[0], "allow")
        self.assertNotEqual(self.d("git commit -m `rm -rf x`")[0], "allow")

    def test_bash_c_wrapper_judged_per_inner_segment(self):
        self.assertEqual(self.d("bash -lc 'git add a.py && git commit -m x'")[0], "allow")
        self.assertEqual(self.d("bash -lc 'git add a.py && curl -sI https://example.com'")[0], "uncovered")
        self.assertEqual(self.d("sh -c 'git add a.py && git push origin agent'")[0], "deny")


if __name__ == "__main__":
    unittest.main()
