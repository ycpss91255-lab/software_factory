import os
import shutil
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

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

GROWN_SCREEN = """
  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  /ws/.box/i403-codex-review-standards.dddd562331f9bc82.resul
  t.json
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

    def test_grown_screen_wrapped_path_joined(self):
        p = approvals.parse_prompt(GROWN_SCREEN)
        self.assertEqual(p["paths"], [RESULT])
        self.assertFalse(p.get("collapsed"))


AGENT = "i403-codex-review-standards"
CTX = {"worktree": "/ws/.worktree/fix-403-x", "box": "/ws/.box", "ws": "/ws",
       "result_hash": "dddd562331f9bc82"}
PANE, ABOVE, LEAD, USER_TAB, PILOT_TAB = "w1:p6D", "w1:p62", "w1:p40", "w1:t6", "w1:t1D"
SPLIT_RECT_ROWS, START_RATIO = 21, 0.514


class LayoutHerdr:
    def __init__(self, collapsed=H9_SCREEN, full=GROWN_SCREEN, need_rows=11, zoomed=False, above=ABOVE,
                 min_ratio=0.05, resize_fails=False):
        self.collapsed, self.full, self.need_rows, self.zoomed, self.above = collapsed, full, need_rows, zoomed, above
        self.min_ratio, self.resize_fails = min_ratio, resize_fails
        self.ratio, self.focused, self.active_tab, self.other_moved = START_RATIO, LEAD, USER_TAB, False
        self.calls = []

    def rows(self):
        return round(SPLIT_RECT_ROWS * (1 - self.ratio))

    def layout(self):
        return {"zoomed": self.zoomed, "focused_pane_id": self.focused, "tab_id": PILOT_TAB,
                "splits": [{"direction": "down", "id": "split_4_101", "ratio": self.ratio,
                            "rect": {"height": SPLIT_RECT_ROWS, "width": 92, "x": 92, "y": 22}}]}

    def __call__(self, *args):
        self.calls.append(args)
        a = list(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": AGENT, "pane_id": PANE}]}}
        if args[:2] == ("pane", "layout"):
            return {"result": {"layout": self.layout()}}
        if args[:2] == ("pane", "neighbor"):
            d = a[a.index("--direction") + 1]
            nb = self.above if d == "up" else None
            return {"result": {"neighbor": {"direction": d, "pane_id": PANE, "layout": self.layout(),
                                            **({"neighbor_pane_id": nb} if nb else {})}}}
        if args[:2] == ("pane", "zoom"):
            self.zoomed, self.focused, self.active_tab = "--off" not in args, PANE, PILOT_TAB
            return {"result": {"type": "pane_zoom"}}
        if args[:2] in (("tab", "focus"), ("agent", "focus"), ("workspace", "focus")):
            self.other_moved = True
            return {}
        if args[:2] == ("pane", "resize"):
            if self.resize_fails:
                raise RuntimeError("herdr pane resize 失敗")
            target, d, amt = a[a.index("--pane") + 1], a[a.index("--direction") + 1], float(a[a.index("--amount") + 1])
            if (target, d) == (PANE, "up"):
                self.ratio = max(self.min_ratio, self.ratio - amt)
            elif (target, d) == (self.above, "down"):
                self.ratio = min(0.95, self.ratio + amt)
            else:
                self.other_moved = True
            return {"result": {"resize": {"changed": True, "layout": self.layout()}}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.full if self.rows() >= self.need_rows else self.collapsed}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]

    def kinds(self):
        return {c[:2] for c in self.calls}

    def unchanged(self, test):
        test.assertAlmostEqual(self.ratio, START_RATIO, places=6)
        test.assertFalse(self.other_moved)
        test.assertEqual((self.focused, self.active_tab, self.zoomed), (LEAD, USER_TAB, False))
        test.assertNotIn(("pane", "zoom"), self.kinds())


class HandleCollapsedTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.tmp = tempfile.mkdtemp()
        self.audit = os.path.join(self.tmp, "approvals-403.jsonl")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(approvals, "_sleep", lambda s: None, create=True)
        p.start()
        self.addCleanup(p.stop)

    def run_handle(self, herdr):
        return approvals.handle(self.pol, "reviewer", "codex", AGENT, CTX, CTX["worktree"], herdr, self.audit)

    def test_collapsed_prompt_grown_read_and_own_result_approved(self):
        for scr in (H8_SCREEN, H9_SCREEN, H10_SCREEN):
            h = LayoutHerdr(collapsed=scr)
            res = self.run_handle(h)
            self.assertEqual(res["action"], "approved", res)
            self.assertEqual(h.keys(), [(PANE, "y")])
            self.assertIn("i403-codex-review-standards.dddd562331f9bc82.result.json", res["target"])
            h.unchanged(self)

    def test_clamped_growth_restored_exactly(self):
        h = LayoutHerdr(min_ratio=0.45)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "approved", res)
        h.unchanged(self)

    def test_still_collapsed_after_growth_escalates_without_keys(self):
        h = LayoutHerdr(full=H9_SCREEN)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        h.unchanged(self)

    def test_tab_already_zoomed_is_left_alone_and_escalates(self):
        h = LayoutHerdr(zoomed=True)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        self.assertNotIn(("pane", "resize"), h.kinds())
        self.assertNotIn(("pane", "zoom"), h.kinds())
        self.assertTrue(h.zoomed)

    def test_no_pane_above_escalates_without_resize(self):
        h = LayoutHerdr(above=None)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        h.unchanged(self)
        self.assertNotIn(("pane", "resize"), h.kinds())

    def test_resize_failure_escalates_without_keys(self):
        h = LayoutHerdr(resize_fails=True)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        h.unchanged(self)


if __name__ == "__main__":
    unittest.main()
