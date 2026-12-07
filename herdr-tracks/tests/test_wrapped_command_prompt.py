import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

PILOT_B_SCREEN = """
  Would you like to run the following
  command?

  Environment: local

  Reason: 允許查詢 GitHub PR #533
  並核對指定的提交嗎？

  $ GH_TOKEN=$(gh auth token --user
  tester-acct) gh pr view 533 -R o/r
  --json headRefOid,baseRefOid,body,files
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `GH_TOKEN=$(gh auth
  Press enter to confirm or esc to cancel
"""
PILOT_B_CMD = "GH_TOKEN=$(gh auth token --user tester-acct) gh pr view 533 -R o/r --json headRefOid,baseRefOid,body,files"

HARD_SPLIT_SCREEN = """
  Would you like to run the following
  command?

  $ python3 -m unittest discover -s
  /ws/.worktree/fix-1-x/herdr-tracks/test
  s
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands
     that start with `python3 -m unittest
  Press enter to confirm or esc to cancel
"""

WRAPPED_EDIT_SCREEN = """
  Would you like to make the following
  edits?

  Description: Apply proposed file edits
  Destination:
  /ws/.box/n.md

› 1. Yes, proceed (y)
"""

SHORT_WORD_SCREEN = """
  Would you like to run the following
  command?

  $ for f in a b; do echo "$f"
  done
  echo end of the loop now
› 1. Yes, proceed (y)
"""


def parse(case, screen):
    p = approvals.parse_prompt(screen)
    case.assertIsNotNone(p, "折行的核准提示必須被辨識")
    return p


class WrappedQuestionTest(unittest.TestCase):
    def test_question_split_over_two_lines_is_a_command_prompt(self):
        p = parse(self, PILOT_B_SCREEN)
        self.assertEqual(p["type"], "command")

    def test_command_wrapped_at_spaces_joins_back_to_the_original(self):
        self.assertEqual(parse(self, PILOT_B_SCREEN)["command"], PILOT_B_CMD)

    def test_edit_question_split_over_two_lines_is_an_edit_prompt(self):
        p = parse(self, WRAPPED_EDIT_SCREEN)
        self.assertEqual((p["type"], p["paths"]), ("edit", ["/ws/.box/n.md"]))

    def test_short_single_word_line_is_not_a_hard_split(self):
        p = parse(self, SHORT_WORD_SCREEN)
        self.assertEqual(p["command"], 'for f in a b; do echo "$f" done echo end of the loop now')

    def test_bypass_full_width_single_token_line_is_not_joined_with_a_space(self):
        p = parse(self, HARD_SPLIT_SCREEN)
        self.assertEqual(p["type"], "command")
        self.assertEqual(p["command"], "")
        self.assertTrue(p.get("ambiguous"))
        self.assertNotIn("herdr-tracks/test s", p.get("visible", ""))


class BreakInsideTokenTest(unittest.TestCase):
    def screen(self, first, second):
        return ("  Would you like to run the following\n  command?\n\n"
                f"  $ {first}\n  {second}\n  echo done with the check\n› 1. Yes, proceed (y)\n")

    def test_bypass_line_ending_in_a_hyphen_is_not_joined_with_a_space(self):
        p = parse(self, self.screen("cat /ws/.worktree/fix-1-x/herdr-", "tracks/a.py"))
        self.assertEqual(p["command"], "")
        self.assertTrue(p.get("ambiguous"))

    def test_bypass_line_ending_in_a_slash_is_not_joined_with_a_space(self):
        p = parse(self, self.screen("cat /ws/.worktree/fix-1-x/", "herdr-tracks/a.py"))
        self.assertEqual(p["command"], "")
        self.assertTrue(p.get("ambiguous"))


class WrappedDecisionTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.ctx = {"worktree": "/ws/.worktree/fix-1-x", "box": "/ws/.box", "ws": "/ws", "agent": "i1-codex-tester"}

    def test_hard_split_command_escalates_instead_of_approving_or_rejecting(self):
        v, why, cls, rule = approvals.classify_prompt(self.pol, "tester", parse(self, HARD_SPLIT_SCREEN),
                                                      self.ctx, self.ctx["worktree"])
        self.assertEqual((v, cls, rule), ("escalate", "major", "ambiguous"))
        self.assertIn("#536", why)


if __name__ == "__main__":
    unittest.main()
