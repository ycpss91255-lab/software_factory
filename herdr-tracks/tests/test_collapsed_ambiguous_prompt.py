import os
import shutil
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402
from approval_prompt import parse_prompt  # noqa: E402

AGENT_B = "i391-codex-review-spec-r2"
AGENT_D = "i403-codex-review-spec-r4"
CTX = {"worktree": "/ws/.worktree/fix-391-x", "box": "/ws/.box", "ws": "/ws", "result_hash": "0123456789abcdef"}
PANE, ABOVE, LEFT, LEAD, USER_TAB = "w1:p7N", "w1:p62", "w1:p40", "w1:p40", "w1:t6"
ROWS, COLS, START_V, START_H = 40, 184, 0.6, 0.68

PILOT_B_COLLAPSED = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #533 的 head 後，以指定 reviewer
  帳號送出已存檔的審查？

  $ GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr
  view 533 -R owner-lab-01/software_factory_x --json
  headRefOid --jq .headRefOid | rg -x
  '29c61bc6cc37cf5a7145d5693e13e3f0d604e054' &&
  [… 16 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr
  Press enter to confirm or esc to cancel
"""

PILOT_B_TALL_NARROW = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #533 的 head 後，以指定 reviewer
  帳號送出已存檔的審查？

  $ GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr
  view 533 -R owner-lab-01/software_factory_x --json
  headRefOid --jq .headRefOid | rg -x
  '29c61bc6cc37cf5a7145d5693e13e3f0d604e054' &&
  GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr
  review 533 -R owner-lab-01/software_factory_x --comment
  --body-file
  /ws/.box/i391-codex-review-spec-r2.0123456789abcdef.comment
  .md

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr
     view 533 -R owner-lab-01/software_factory_x --json
     headRefOid --jq .headRefOid' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOT_B_WIDE = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #533 的 head 後，以指定 reviewer 帳號送出已存檔的審查？

  $ GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr view 533 -R owner-lab-01/software_factory_x
  --json headRefOid --jq .headRefOid | rg -x '29c61bc6cc37cf5a7145d5693e13e3f0d604e054' &&
  GH_TOKEN=$(gh auth token --user reviewer-acct-01) gh pr review 533 -R owner-lab-01/software_factory_x
  --comment --body-file /ws/.box/i391-codex-review-spec-r2.0123456789abcdef.comment.md

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `GH_TOKEN=$(gh auth token --user
     reviewer-acct-01) gh pr view 533 -R owner-lab-01/software_factory_x --json headRefOid' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOT_D_COLLAPSED = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #479 的 head
  後送出指定檔案中的審查留言嗎？

  $ export GH_TOKEN=$(gh auth token --user
  reviewer-acct-01)
  review_head=$(gh pr view 479 --repo
  owner-lab-01/software_factory_x --json headRefOid --jq
  .headRefOid) &&
  [… 18 lines] ^a view all
› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)
  Press enter to confirm or esc to cancel
"""

PILOT_D_TALL_NARROW = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #479 的 head
  後送出指定檔案中的審查留言嗎？

  $ export GH_TOKEN=$(gh auth token --user
  reviewer-acct-01)
  review_head=$(gh pr view 479 --repo
  owner-lab-01/software_factory_x --json headRefOid --jq
  .headRefOid) &&
  test "$review_head" =
  29c61bc6cc37cf5a7145d5693e13e3f0d604e054 && gh pr review
  479 --repo owner-lab-01/software_factory_x --comment
  --body-file
  /ws/.box/i403-codex-review-spec-r4.0123456789abcdef.comment
  .md

› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOT_D_WIDE = """
  Would you like to run the following command?

  Environment: local

  Reason: 允許確認 PR #479 的 head 後送出指定檔案中的審查留言嗎？

  $ export GH_TOKEN=$(gh auth token --user reviewer-acct-01)
  review_head=$(gh pr view 479 --repo owner-lab-01/software_factory_x --json headRefOid --jq .headRefOid) &&
  test "$review_head" = 29c61bc6cc37cf5a7145d5693e13e3f0d604e054 && gh pr review 479 --repo
  owner-lab-01/software_factory_x --comment --body-file
  /ws/.box/i403-codex-review-spec-r4.0123456789abcdef.comment.md

› 1. Yes, proceed (y)
  2. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOT_A_COLLAPSED = """
  Would you like to run the following command?

  Environment: local

  Reason: 是否允許以已通過檢查的描述開立 #395 到 agent 的
  PR？

  $ GH_TOKEN=$(gh auth token --user builder-acct-01) gh
  pr create --repo owner-lab-01/software_factory_x --base
  agent --head feat/395-session-message-verify --title
  '驗證 session message 的收件來源與狀態（#395）'
  --body-file
  [… 14 lines] ^a view all
› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `GH_TOKEN=$(gh auth token --user builder-acct-01) gh
  Press enter to confirm or esc to cancel
"""

PILOT_A_TALL_NARROW = """
  Would you like to run the following command?

  Environment: local

  Reason: 是否允許以已通過檢查的描述開立 #395 到 agent 的
  PR？

  $ GH_TOKEN=$(gh auth token --user builder-acct-01) gh
  pr create --repo owner-lab-01/software_factory_x --base
  agent --head feat/395-session-message-verify --title
  '驗證 session message 的收件來源與狀態（#395）'
  --body-file
  /ws/.box/i395-codex-builder-pilot-a-anon.0123456789abcdef
  .comment.md

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with
     `GH_TOKEN=$(gh auth token --user builder-acct-01) gh
     pr create' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOT_A_WIDE = """
  Would you like to run the following command?

  Environment: local

  Reason: 是否允許以已通過檢查的描述開立 #395 到 agent 的 PR？

  $ GH_TOKEN=$(gh auth token --user builder-acct-01) gh pr create --repo owner-lab-01/software_factory_x
  --base agent --head feat/395-session-message-verify --title '驗證 session message 的收件來源與狀態（#395）'
  --body-file /ws/.box/i395-codex-builder-pilot-a-anon.0123456789abcdef.comment.md

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `GH_TOKEN=$(gh auth token --user
     builder-acct-01) gh pr create' (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

PILOTS = {"B": (AGENT_B, PILOT_B_COLLAPSED, PILOT_B_TALL_NARROW, PILOT_B_WIDE),
          "D": (AGENT_D, PILOT_D_COLLAPSED, PILOT_D_TALL_NARROW, PILOT_D_WIDE),
          "A": ("i395-codex-builder", PILOT_A_COLLAPSED, PILOT_A_TALL_NARROW, PILOT_A_WIDE)}


class GridHerdr:
    def __init__(self, pilot="B", need_rows=30, need_cols=90, widen_alone=False, zoomed=False, above=ABOVE, left=LEFT):
        self.agent, self.collapsed, self.narrow, self.wide = PILOTS[pilot]
        self.need_rows, self.need_cols, self.widen_alone = need_rows, need_cols, widen_alone
        self.zoomed, self.above, self.left = zoomed, above, left
        self.v, self.h, self.focused, self.other_moved = START_V, START_H, LEAD, False
        self.calls = []

    def rows(self):
        return round(ROWS * (1 - self.v))

    def cols(self):
        return round(COLS * (1 - self.h))

    def screen(self):
        tall, wide = self.rows() >= self.need_rows, self.cols() >= self.need_cols
        if wide and (tall or self.widen_alone):
            return self.wide
        return self.narrow if tall else self.collapsed

    def layout(self):
        return {"zoomed": self.zoomed, "focused_pane_id": self.focused, "tab_id": "w1:t1D",
                "splits": [{"direction": "right", "id": "split_h", "ratio": self.h,
                            "rect": {"height": ROWS, "width": COLS, "x": 0, "y": 0}},
                           {"direction": "down", "id": "split_v", "ratio": self.v,
                            "rect": {"height": ROWS, "width": COLS // 2, "x": COLS // 2, "y": 0}}]}

    def __call__(self, *args):
        self.calls.append(args)
        a = list(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": self.agent, "pane_id": PANE}]}}
        if args[:2] == ("pane", "layout"):
            return {"result": {"layout": self.layout()}}
        if args[:2] == ("pane", "neighbor"):
            d = a[a.index("--direction") + 1]
            nb = {"up": self.above, "left": self.left}.get(d)
            return {"result": {"neighbor": {"direction": d, "pane_id": PANE, "layout": self.layout(),
                                            **({"neighbor_pane_id": nb} if nb else {})}}}
        if args[:2] in (("pane", "zoom"), ("tab", "focus"), ("agent", "focus"), ("workspace", "focus")):
            self.other_moved = True
            return {}
        if args[:2] == ("pane", "resize"):
            target, d, amt = a[a.index("--pane") + 1], a[a.index("--direction") + 1], float(a[a.index("--amount") + 1])
            if (target, d) == (PANE, "up"):
                self.v = max(0.05, self.v - amt)
            elif (target, d) == (self.above, "down"):
                self.v = min(0.95, self.v + amt)
            elif (target, d) == (PANE, "left"):
                self.h = max(0.05, self.h - amt)
            elif (target, d) == (self.left, "right"):
                self.h = min(0.95, self.h + amt)
            else:
                self.other_moved = True
            return {"result": {"resize": {"changed": True, "layout": self.layout()}}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.screen()}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]

    def resized(self, d):
        return [c for c in self.calls if c[:2] == ("pane", "resize") and c[2:4] == ("--pane", PANE) and d in c]

    def unchanged(self, test):
        test.assertAlmostEqual(self.v, START_V, places=6)
        test.assertAlmostEqual(self.h, START_H, places=6)
        test.assertFalse(self.other_moved)
        test.assertEqual((self.focused, self.zoomed), (LEAD, False))


class FixtureTest(unittest.TestCase):
    def test_real_screens_are_collapsed(self):
        for name, (_, collapsed, _, _) in PILOTS.items():
            with self.subTest(pilot=name):
                self.assertTrue(parse_prompt(collapsed).get("collapsed"))

    def test_grown_but_narrow_screens_are_ambiguous(self):
        for name, (_, _, narrow, _) in PILOTS.items():
            with self.subTest(pilot=name):
                p = parse_prompt(narrow)
                self.assertFalse(p.get("collapsed"), p)
                self.assertTrue(p.get("ambiguous"), p)

    def test_grown_and_widened_screens_parse_to_a_full_command(self):
        for name, (_, _, _, wide) in PILOTS.items():
            with self.subTest(pilot=name):
                p = parse_prompt(wide)
                self.assertFalse(p.get("collapsed") or p.get("ambiguous"), p)
                self.assertIn("--body-file /ws/.box/", p["command"])
                self.assertIn(".0123456789abcdef.comment.md", p["command"])


class GrowAndWidenTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        p = mock.patch.object(approvals, "_sleep", lambda s: None)
        p.start()
        self.addCleanup(p.stop)
        self.pol = policy.load()

    def run_handle(self, h):
        return approvals.handle(self.pol, "reviewer", "codex", h.agent, CTX, CTX["worktree"], h,
                                os.path.join(self.tmp, "approvals.jsonl"))

    def expected(self, h):
        verdict, _, _, rule = approvals.classify_prompt(self.pol, "reviewer", parse_prompt(h.wide),
                                                        dict(CTX, agent=h.agent), CTX["worktree"])
        return {"approve": "approved", "reject": "rejected", "escalate": "escalate"}[verdict], rule

    def test_collapsed_and_narrow_prompt_is_grown_and_widened_then_judged(self):
        for pilot in PILOTS:
            with self.subTest(pilot=pilot):
                h = GridHerdr(pilot)
                action, rule = self.expected(h)
                self.assertNotIn(rule, ("collapsed", "ambiguous"))
                res = self.run_handle(h)
                self.assertEqual(res["action"], action, res)
                self.assertTrue(res["target"])
                self.assertTrue(h.resized("up"))
                self.assertTrue(h.resized("left"))
                h.unchanged(self)

    def test_no_pane_above_widens_alone(self):
        h = GridHerdr(above=None, widen_alone=True)
        action, _ = self.expected(h)
        res = self.run_handle(h)
        self.assertEqual(res["action"], action, res)
        self.assertTrue(res["target"])
        self.assertFalse(h.resized("up"))
        self.assertTrue(h.resized("left"))
        h.unchanged(self)

    def test_bypass_still_unreadable_escalates_without_keys_and_restores(self):
        for kw in ({"need_cols": 10 ** 6}, {"need_rows": 10 ** 6}, {"left": None}):
            with self.subTest(**{k: str(v) for k, v in kw.items()}):
                h = GridHerdr(**kw)
                res = self.run_handle(h)
                self.assertEqual(res["action"], "escalate", res)
                self.assertEqual(h.keys(), [])
                h.unchanged(self)

    def test_zoomed_tab_is_not_resized(self):
        h = GridHerdr(zoomed=True)
        res = self.run_handle(h)
        self.assertEqual(res["action"], "escalate", res)
        self.assertEqual([c for c in h.calls if c[:2] == ("pane", "resize")], [])
        self.assertEqual(h.keys(), [])


class CollapsedReasonTest(unittest.TestCase):
    def test_collapsed_escalation_asks_to_grow_and_widen(self):
        verdict, why, _, rule = approvals.classify_prompt(policy.load(), "reviewer", parse_prompt(PILOT_B_COLLAPSED),
                                                          dict(CTX, agent=AGENT_B), CTX["worktree"])
        self.assertEqual((verdict, rule), ("escalate", "collapsed"))
        self.assertIn("調高", why)
        self.assertIn("加寬", why)


if __name__ == "__main__":
    unittest.main()
