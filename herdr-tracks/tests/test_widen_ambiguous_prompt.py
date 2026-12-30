import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
from approval_prompt import parse_prompt  # noqa: E402

AGENT = "i403-codex-review-spec"
CTX = {"worktree": "/ws/.worktree/fix-403-x", "box": "/ws/.box", "ws": "/ws", "result_hash": "dddd562331f9bc82"}
PANE, LEFT, LEAD, USER_TAB, PILOT_TAB = "w1:p7N", "w1:p40", "w1:p40", "w1:t6", "w1:t1D"
SPLIT_W, START_RATIO = 184, 0.326

PILOT_D_NARROW = """
  Would you like to run the following command?

  Environment: local

  Reason: 是否允許查閱 issue #403 已刊登的研究報告？

  $ GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh
  api
  repos/owner-lab-01/software_factory_x/issues/comments/74
  60038093 --jq '{issue_url,body}'

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh
↓
  Press enter to confirm or esc to cancel
"""

PILOT_D_WIDE = """
  Would you like to run the following command?

  Environment: local

  Reason: 是否允許查閱 issue #403 已刊登的研究報告？

  $ GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh api
  repos/owner-lab-01/software_factory_x/issues/comments/7460038093 --jq
  '{issue_url,body}'

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `GH_TOKEN=$(gh auth
     token --user reviewer-acct-01) gh api' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
FULL_CMD = ("GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh api "
            "repos/owner-lab-01/software_factory_x/issues/comments/7460038093 --jq '{issue_url,body}'")

PILOT_D_UNWRAPPED = PILOT_D_WIDE.replace("api\n  repos/", "api repos/").replace("--jq\n  '", "--jq '")

PILOT_B_NARROW = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許建立任務指定的獨立 verify worktree 嗎？

  $ git worktree add --detach
  /ws/pilot-b-anon-dir/worktree/391/verify
  2bb2671b330926a8a42ef2bcf44f522998d47dfe


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `git worktree add --detach /ws/pilot-b-anon-dir/
     worktree/391/verify
↓
  Press enter to confirm or esc to cancel
"""

PILOT_B_WIDE = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許建立任務指定的獨立 verify worktree 嗎？

  $ git worktree add --detach /ws/pilot-b-anon-dir/worktree/391/verify
  2bb2671b330926a8a42ef2bcf44f522998d47dfe

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `git worktree add
     --detach /ws/pilot-b-anon-dir/worktree/391/verify' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
PILOT_B_CMD = "git worktree add --detach /ws/pilot-b-anon-dir/worktree/391/verify 2bb2671b330926a8a42ef2bcf44f522998d47dfe"


class WidthHerdr:
    def __init__(self, narrow=PILOT_D_NARROW, wide=PILOT_D_WIDE, need_cols=80, zoomed=False, left=LEFT, right=None):
        self.narrow, self.wide, self.need_cols, self.zoomed, self.left = narrow, wide, need_cols, zoomed, left
        self.ratio, self.focused, self.active_tab, self.other_moved = START_RATIO, LEAD, USER_TAB, False
        self.right = right
        if right:
            self.ratio = 0.5
        self.calls = []

    def cols(self):
        if self.right:
            return round(SPLIT_W * self.ratio)
        return round(SPLIT_W * (1 - self.ratio)) // 2

    def layout(self):
        return {"zoomed": self.zoomed, "focused_pane_id": self.focused, "tab_id": PILOT_TAB,
                "splits": [{"direction": "right", "id": "split_1_7", "ratio": self.ratio,
                            "rect": {"height": 54, "width": SPLIT_W, "x": 0, "y": 0}}]}

    def __call__(self, *args):
        self.calls.append(args)
        a = list(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": AGENT, "pane_id": PANE}]}}
        if args[:2] == ("pane", "layout"):
            return {"result": {"layout": self.layout()}}
        if args[:2] == ("pane", "neighbor"):
            d = a[a.index("--direction") + 1]
            nb = {"left": self.left, "right": self.right}.get(d)
            return {"result": {"neighbor": {"direction": d, "pane_id": PANE, "layout": self.layout(),
                                            **({"neighbor_pane_id": nb} if nb else {})}}}
        if args[:2] in (("pane", "zoom"), ("tab", "focus"), ("agent", "focus"), ("workspace", "focus")):
            self.other_moved = True
            return {}
        if args[:2] == ("pane", "resize"):
            target, d, amt = a[a.index("--pane") + 1], a[a.index("--direction") + 1], float(a[a.index("--amount") + 1])
            if self.right and (target, d) == (PANE, "right"):
                self.ratio = min(0.95, self.ratio + amt)
            elif self.right and (target, d) == (self.right, "left"):
                self.ratio = max(0.05, self.ratio - amt)
            elif self.left and (target, d) == (PANE, "left"):
                self.ratio = max(0.05, self.ratio - amt)
            elif self.left and (target, d) == (self.left, "right"):
                self.ratio = min(0.95, self.ratio + amt)
            else:
                self.other_moved = True
            return {"result": {"resize": {"changed": True, "layout": self.layout()}}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.wide if self.cols() >= self.need_cols else self.narrow}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]

    def resized(self):
        return [c for c in self.calls if c[:2] == ("pane", "resize")]

    def unchanged(self, test):
        test.assertAlmostEqual(self.ratio, START_RATIO, places=6)
        test.assertFalse(self.other_moved)
        test.assertEqual((self.focused, self.active_tab, self.zoomed), (LEAD, USER_TAB, False))


class FixtureTest(unittest.TestCase):
    def test_pilot_d_narrow_screen_is_ambiguous(self):
        p = parse_prompt(PILOT_D_NARROW)
        self.assertTrue(p.get("ambiguous"), p)

    def test_widened_screen_parses_to_the_full_command(self):
        self.assertEqual(parse_prompt(PILOT_D_WIDE), {"type": "command", "command": FULL_CMD})


class PilotBLongShaFixtureTest(unittest.TestCase):
    def test_narrow_screen_with_a_full_width_sha_is_ambiguous(self):
        self.assertTrue(parse_prompt(PILOT_B_NARROW).get("ambiguous"))

    def test_widened_screen_parses_to_the_full_command(self):
        self.assertEqual(parse_prompt(PILOT_B_WIDE), {"type": "command", "command": PILOT_B_CMD})


class WidenAndRereadTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(approvals, "_sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        self.pol = policy.load()

    def run_handle(self, h, role="reviewer"):
        return approvals.handle(self.pol, role, "codex", AGENT, CTX, CTX["worktree"], h,
                                os.path.join(self.tmp, "approvals-403.jsonl"))

    def expected(self, role="reviewer"):
        return approvals.classify_prompt(self.pol, role, approvals.parse_prompt(PILOT_D_UNWRAPPED), dict(CTX, agent=AGENT),
                                         CTX["worktree"])

    def test_ambiguous_prompt_is_widened_and_judged_by_policy(self):
        h = WidthHerdr(wide=PILOT_D_UNWRAPPED)
        res = self.run_handle(h)
        self.assertEqual(self.expected()[0], "approve")
        self.assertEqual(res["action"], "approved", res)
        self.assertEqual(h.keys(), [(PANE, "y")])
        self.assertIn("issues/comments/746003809", res["target"])
        self.assertTrue([c for c in h.resized() if c[2:4] == ("--pane", PANE) and "left" in c])
        h.unchanged(self)

    def test_api_break_disappears_after_further_widening(self):
        class ThreeWidths(WidthHerdr):
            unwrapped = False

            def __call__(self, *args):
                result = super().__call__(*args)
                if args[:2] == ("pane", "read") and self.cols() >= 150:
                    self.unwrapped = True
                    return {"raw": PILOT_D_UNWRAPPED}
                return result

        h = ThreeWidths(left=None, right="w1:p8", need_cols=110)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "approved", res)
        self.assertTrue(h.unwrapped)
        self.assertEqual(h.keys(), [(PANE, "y")])
        self.assertIn("gh api repos/", res["target"])
        self.assertIn("issues/comments/746003809", res["target"])
        self.assertAlmostEqual(h.ratio, 0.5, places=6)
        self.assertFalse(h.other_moved)

    def test_unchanged_api_break_escalates_without_keys(self):
        h = WidthHerdr(narrow=PILOT_D_WIDE, wide=PILOT_D_WIDE)
        res = self.run_handle(h)
        self.assertEqual((res["action"], h.keys()), ("escalate", []))

    def test_api_break_persists_after_hard_split_is_resolved(self):
        h = WidthHerdr(narrow=PILOT_D_NARROW, wide=PILOT_D_WIDE)
        res = self.run_handle(h)
        self.assertEqual((res["action"], h.keys()), ("escalate", []))
        h.unchanged(self)

    def test_pilot_b_long_sha_is_widened_and_judged_by_policy(self):
        h = WidthHerdr(narrow=PILOT_B_NARROW, wide=PILOT_B_WIDE)
        res = self.run_handle(h, "tester")
        verdict, _, _, rule = approvals.classify_prompt(self.pol, "tester", parse_prompt(PILOT_B_WIDE),
                                                        dict(CTX, agent=AGENT), CTX["worktree"])
        self.assertNotEqual(rule, "ambiguous")
        self.assertEqual(res["action"], {"approve": "approved", "reject": "rejected", "escalate": "escalate"}[verdict])
        self.assertIn("git worktree add --detach", res["target"])
        self.assertTrue(h.resized())
        h.unchanged(self)

    def test_bypass_still_ambiguous_after_widening_escalates_without_keys(self):
        h = WidthHerdr(need_cols=10 ** 6)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.keys(), [])
        self.assertTrue(h.resized())
        h.unchanged(self)

    def test_zoomed_tab_is_not_resized(self):
        h = WidthHerdr(zoomed=True)
        h.zoomed = True
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.resized(), [])
        self.assertEqual(h.keys(), [])

    def test_no_left_neighbour_escalates_without_resizing(self):
        h = WidthHerdr(left=None)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual(h.resized(), [])
        self.assertEqual(h.keys(), [])

    def test_left_column_widens_right_and_restores_after_reread(self):
        for need_cols, code, keys in ((118, 0, [(PANE, "y")]), (SPLIT_W + 1, 3, [])):
            with self.subTest(exit_code=code):
                h = WidthHerdr(wide=PILOT_D_UNWRAPPED, left=None, right="w1:p8", need_cols=need_cols)
                rc = approvals.main(["handle", "--agent", AGENT, "--kind", "codex", "--role", "reviewer",
                                     "--cwd", CTX["worktree"], "--worktree", CTX["worktree"],
                                     "--audit-file", os.path.join(self.tmp, "approvals.jsonl")], herdr=h)
                self.assertEqual(rc, code)
                self.assertEqual(h.keys(), keys)
                moves = [(c[c.index("--pane") + 1], c[c.index("--direction") + 1]) for c in h.resized()]
                self.assertIn((PANE, "right"), moves)
                self.assertIn((h.right, "left"), moves)
                self.assertFalse(h.other_moved)
                self.assertAlmostEqual(h.ratio, 0.5, places=6)


if __name__ == "__main__":
    unittest.main()
