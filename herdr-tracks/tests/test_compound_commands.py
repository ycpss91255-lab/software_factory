"""複合指令與多段落指令的核准判定（#222）：逐段判斷，任一段未涵蓋就整體上報；不得只檢查截斷後的前綴。
全部以假畫面與政策判定測試，不連真實 herdr。"""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, os.path.join(HERE, "..", "tools"))
import approvals  # noqa: E402
import policy  # noqa: E402

CTX = {"worktree": "/w/demo_ws/.worktree/feat-1-x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws",
       "skill": "/s/skill", "config_dir": "/c"}
CWD = CTX["worktree"]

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
        v, why = approvals.decide(pol, "builder", p, CTX, CWD)
        self.assertEqual(v, "reject")
        self.assertIn("push", why)

    def test_unbalanced_quote_escalates(self):
        pol = policy.load()
        v, _ = approvals.decide(pol, "builder", {"type": "command", "command": 'git commit -m "abc'}, CTX, CWD)
        self.assertEqual(v, "escalate")

    def test_plain_multi_paragraph_message_is_approved(self):
        pol = policy.load()
        cmd = 'git add a.py && git commit -m "subject line\n\nRed: abc1234"'
        p = approvals.parse_prompt(self.screen(cmd))
        self.assertEqual(approvals.decide(pol, "builder", p, CTX, CWD)[0], "approve")


if __name__ == "__main__":
    unittest.main()
