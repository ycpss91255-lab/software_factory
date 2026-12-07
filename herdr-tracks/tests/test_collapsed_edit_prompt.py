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


AGENT = "i403-codex-review-standards"
CTX = {"worktree": "/ws/.worktree/fix-403-x", "box": "/ws/.box", "ws": "/ws",
       "result_hash": "dddd562331f9bc82"}


class ZoomHerdr:
    def __init__(self, collapsed=H9_SCREEN, full=ZOOMED_SCREEN, zoomed=False, zoom_fails=False):
        self.collapsed, self.full, self.zoomed, self.zoom_fails = collapsed, full, zoomed, zoom_fails
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": AGENT, "pane_id": "w1:p6D"}]}}
        if args[:2] == ("pane", "layout"):
            return {"result": {"layout": {"zoomed": self.zoomed}}}
        if args[:2] == ("pane", "zoom"):
            if self.zoom_fails:
                raise RuntimeError("herdr pane zoom 失敗")
            self.zoomed = args[-1] == "--on"
            return {"result": {"type": "pane_zoom"}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.full if self.zoomed else self.collapsed}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]

    def zooms(self):
        return [c[-1] for c in self.calls if c[:2] == ("pane", "zoom")]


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

    def test_collapsed_prompt_is_zoomed_read_and_own_result_approved(self):
        for scr in (H8_SCREEN, H9_SCREEN, H10_SCREEN):
            h = ZoomHerdr(collapsed=scr)
            res = self.run_handle(h)
            self.assertEqual(res["action"], "approved", res)
            self.assertEqual(h.keys(), [("w1:p6D", "y")])
            self.assertEqual(h.zooms(), ["--on", "--off"])
            self.assertFalse(h.zoomed)
            self.assertIn("i403-codex-review-standards.dddd562331f9bc82.result.json", res["target"])

    def test_still_collapsed_after_zoom_escalates_without_keys(self):
        h = ZoomHerdr(full=H9_SCREEN)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        self.assertEqual(h.zooms()[-1], "--off")
        self.assertFalse(h.zoomed)

    def test_tab_already_zoomed_is_left_alone_and_escalates(self):
        h = ZoomHerdr(zoomed=True, full=H9_SCREEN)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        self.assertEqual(h.zooms(), [])
        self.assertTrue(h.zoomed)

    def test_zoom_failure_escalates_without_keys(self):
        h = ZoomHerdr(zoom_fails=True)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])


if __name__ == "__main__":
    unittest.main()
