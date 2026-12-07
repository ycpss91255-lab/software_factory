import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402

H9_SCREEN = """
  Would you like to make the following edits?

  Description: Apply proposed file edits
  [… 6 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)
  Press enter to confirm or esc to cancel
"""

H10_SCREEN = """
  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  [… 6 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)
  Press enter to confirm or esc to cancel
"""

H8_SCREEN = """
  Would you like to make the following edits?

  [… 6 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)
  Press enter to confirm or esc to cancel
"""

RESULT = "/ws/.box/i403-codex-review-standards.dddd562331f9bc82.result.json"

ZOOMED_SCREEN = f"""• Added ~/ws/.box/i403-codex-review-standards.dddd562331f9bc82.result.json (+1 -0)
    1 +{{"status": "ok"}}
    + Show details


  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination: {RESULT}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


class ParseCollapsedTest(unittest.TestCase):
    def test_collapsed_screens_flagged_and_marker_not_a_path(self):
        for name, scr in (("h8", H8_SCREEN), ("h9", H9_SCREEN), ("h10", H10_SCREEN)):
            p = approvals.parse_prompt(scr)
            self.assertEqual(p["type"], "edit", name)
            self.assertEqual(p["paths"], [], name)
            self.assertTrue(p.get("collapsed"), name)

    def test_full_screen_not_collapsed(self):
        p = approvals.parse_prompt(ZOOMED_SCREEN)
        self.assertEqual(p["paths"], [RESULT])
        self.assertFalse(p.get("collapsed"))


if __name__ == "__main__":
    unittest.main()
