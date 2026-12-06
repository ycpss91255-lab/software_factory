import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import policy  # noqa: E402

AGENT = "i391-codex-review-spec"
HASH = "3f2218619cd33ab9"
OWN = f"/ws/.box/{AGENT}.{HASH}.result.json"
CWD = "/ws/.worktree/fix-391-x"
CTX = {"worktree": CWD, "box": "/ws/.box", "ws": "/ws", "agent": AGENT, "result_hash": HASH}
READ_ONLY = ("reviewer", "researcher")

SCREEN = """  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  {dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


class ReadOnlyRoleOwnResultEditTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, paths, role, ctx=CTX):
        return approvals.classify_prompt(self.pol, role, {"type": "edit", "paths": paths}, ctx, CWD)

    def test_own_result_edit_approved(self):
        for role in READ_ONLY + ("tester",):
            v = self.d([OWN], role)
            self.assertEqual(v[0], "approve", (role, v))

    def test_pilot8_screen_approved(self):
        v = approvals.classify_prompt(self.pol, "reviewer", approvals.parse_prompt(SCREEN.format(dest=OWN)), CTX, CWD)
        self.assertEqual(v[0], "approve", v)

    def test_other_agent_result_rejected(self):
        for role in READ_ONLY:
            for p in (f"/ws/.box/i391-codex-builder.{HASH}.result.json",
                      f"/ws/.box/i391-codex-review-code.{HASH}.result.json"):
                self.assertEqual(self.d([p], role)[0], "reject", (role, p))

    def test_other_round_result_rejected(self):
        for role in READ_ONLY:
            self.assertEqual(self.d([f"/ws/.box/{AGENT}.0000000000000000.result.json"], role)[0], "reject", role)

    def test_worktree_and_box_files_rejected(self):
        for role in READ_ONLY:
            for p in (f"{CWD}/herdr-tracks/use/approvals.py", "/ws/.box/notes.md", "fix.py"):
                v = self.d([p], role)
                self.assertEqual((v[0], v[3]), ("reject", "role"), (role, p, v))

    def test_own_result_mixed_with_other_file_rejected(self):
        for role in READ_ONLY:
            self.assertEqual(self.d([OWN, f"{CWD}/a.py"], role)[0], "reject", role)

    def test_without_round_context_rejected(self):
        for drop in ("agent", "result_hash", "box"):
            ctx = {k: v for k, v in CTX.items() if k != drop}
            self.assertEqual(self.d([OWN], "reviewer", ctx=ctx)[0], "reject", drop)

    def test_hard_linked_own_name_rejected(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        box = os.path.join(root, ".box")
        os.makedirs(box)
        state = os.path.join(box, f"{AGENT}.state.json")
        with open(state, "w") as f:
            f.write("{}")
        own = os.path.join(box, f"{AGENT}.{HASH}.result.json")
        os.link(state, own)
        ctx = dict(CTX, box=box, ws=root, worktree=os.path.join(root, "wt"))
        self.assertEqual(self.d([own], "reviewer", ctx=ctx)[0], "reject")


class FakeHerdr:
    def __init__(self, screen):
        self.screen, self.calls = screen, []

    def __call__(self, *args, **kw):
        self.calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": AGENT, "pane_id": "p9"}]}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.screen}
        return {}


class ReviewerHandleTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.box = os.path.join(self.root, ".box")
        self.wt = os.path.join(self.root, ".worktree", "fix-391-x")
        os.makedirs(self.box)
        os.makedirs(self.wt)
        self.ctx = {"worktree": self.wt, "box": self.box, "ws": self.root}
        self.own = os.path.join(self.box, f"{AGENT}.{HASH}.result.json")

    def handle(self, dest, state_hash=HASH):
        if state_hash:
            with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
                json.dump({"hash": state_hash}, f)
        h = FakeHerdr(SCREEN.format(dest=dest))
        res = approvals.handle(self.pol, "reviewer", "codex", AGENT, self.ctx, self.wt, h,
                               os.path.join(self.box, "approvals-391.jsonl"), now="2026-12-07T00:00:00Z")
        return res, h

    def test_own_result_sends_y(self):
        res, h = self.handle(self.own)
        self.assertEqual(res["action"], "approved", res)
        self.assertIn(("pane", "send-keys", "p9", "y"), h.calls)

    def test_no_state_rejected(self):
        res, h = self.handle(self.own, state_hash=None)
        self.assertEqual(res["action"], "rejected", res)
        self.assertIn(("pane", "send-keys", "p9", "esc"), h.calls)

    def test_worktree_file_rejected(self):
        res, _ = self.handle(os.path.join(self.wt, "a.py"))
        self.assertEqual(res["action"], "rejected", res)


if __name__ == "__main__":
    unittest.main()
