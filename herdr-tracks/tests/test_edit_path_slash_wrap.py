import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
from test_codex_edit_prompt import CTX, CWD  # noqa: E402

INSIDE = "/ws/.worktree/fix-157-x/herdr-tracks/use"
FULL = INSIDE + "/approvals.py"

PROMPT = """{headers}
  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
{dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


def screen(headers, dest):
    return PROMPT.format(headers="\n".join(headers), dest="\n".join("  " + d for d in dest))


class SlashWrapTest(unittest.TestCase):
    def paths(self, headers, dest):
        p = approvals.parse_prompt(screen(headers, dest))
        self.assertEqual(p["type"], "edit")
        return p["paths"]

    def test_continuation_starting_with_slash_joins_when_the_header_lists_the_whole_path(self):
        got = self.paths([f"• Added {FULL} (+3 -0)", "    1 +x"], [INSIDE, "/approvals.py"])
        self.assertEqual(got, [FULL])

    def test_wrapped_header_is_reassembled_before_matching(self):
        got = self.paths([f"• Edited {INSIDE}", "/approvals.py (+1 -1)", "    1 -x", "    1 +y"], [INSIDE, "/approvals.py"])
        self.assertEqual(got, [FULL])

    def test_path_wrapped_over_three_lines_with_a_slash_in_the_middle(self):
        got = self.paths([f"• Added {FULL} (+3 -0)"], ["/ws/.worktree/fix-157-x/herdr-tracks", "/use/approv", "als.py"])
        self.assertEqual(got, [FULL])

    def test_multiple_destinations_stay_separate(self):
        got = self.paths([f"• Added {INSIDE}/a.py (+1 -0)", "• Added /ws/.box/b.md (+1 -0)"],
                         [f"{INSIDE}/a.py", "/ws/.box/b.md"])
        self.assertEqual(got, [f"{INSIDE}/a.py", "/ws/.box/b.md"])

    def test_bypass_uncorroborated_slash_line_stays_a_separate_path(self):
        got = self.paths([f"• Added {INSIDE} (+1 -0)"], [INSIDE, "/etc/passwd"])
        self.assertEqual(got, [INSIDE, "/etc/passwd"])

    def test_bypass_header_without_change_counts_is_not_evidence(self):
        got = self.paths([f"• Added {FULL}"], [INSIDE, "/approvals.py"])
        self.assertEqual(got, [INSIDE, "/approvals.py"])

    def test_bypass_prefix_only_match_does_not_swallow_a_real_second_path(self):
        got = self.paths([f"• Added {INSIDE}/etc/passwd.bak (+1 -0)"], [INSIDE, "/etc/passwd"])
        self.assertEqual(got, [INSIDE, "/etc/passwd"])


class SlashWrapDecisionTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def decide(self, headers, dest):
        return approvals.classify_prompt(self.pol, "builder", approvals.parse_prompt(screen(headers, dest)), CTX, CWD)[0]

    def test_wrapped_inside_path_is_approved_not_rejected(self):
        self.assertEqual(self.decide([f"• Added {FULL} (+3 -0)"], [INSIDE, "/approvals.py"]), "approve")

    def test_bypass_inside_path_then_outside_path_is_still_rejected(self):
        self.assertEqual(self.decide([f"• Added {INSIDE} (+1 -0)"], [INSIDE, "/etc/passwd"]), "reject")


if __name__ == "__main__":
    unittest.main()
