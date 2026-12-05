"""codex 檔案編輯核准提示（#346）：approvals 認得「Would you like to make the following edits?」，依 Destination
的寫入路徑判定（全部在本 issue 的 worktree 或 <box> 內才放行，選 1；越界、`..` 跳出、符號連結逃逸、無法解析 → esc），
並與 herdr_drive／lead_run 的 blocked 歸類共用同一個提示辨識函式。全部以假 herdr 測試。"""
import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import approvals  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import test_lead_run  # noqa: E402

# Pilot 7（#157）codex builder pane 的實際畫面（家目錄前綴換成 /ws）
PILOT7_SCREEN = """• Added /ws/.box/i157-codex-builder.877481fe47d51fc9.result.json (+8 -0)
    1 +{
    2 +  "status": "stalled",
    + Show details


  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  /ws/.box/i157-codex-builder.877481fe47d51fc9.result.json


› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
PILOT7_PATH = "/ws/.box/i157-codex-builder.877481fe47d51fc9.result.json"
# result_hash：這一輪的任務 hash（approvals.handle 從 <box>/<agent>.state.json 讀，#348）
CTX = {"worktree": "/ws/.worktree/fix-157-x", "box": "/ws/.box", "ws": "/ws", "agent": "i157-codex-builder",
       "result_hash": "877481fe47d51fc9"}
CWD = CTX["worktree"]

EDIT_SCREEN = """  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
{dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""
CODEX_CMD_SCREEN = """Would you like to run the following command?

  $ python3 -m unittest

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `python3` (p)
  3. No, and tell Codex what to do differently (esc)
"""
CLAUDE_READ_SCREEN = """Read file

  Read(/etc/hostname)

Allow this read outside the working directories?
❯ 1. Yes, allow reading from this directory (always)
  4. Yes, but ask again next time
"""
TRUST_SCREEN = "Quick safety check: Is this a project you created or one you trust?\n❯ 1. Yes, I trust this folder\n"


class FakeHerdr:
    def __init__(self, screen):
        self.screen, self.calls = screen, []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": "i157-codex-builder", "pane_id": "p9"}]}}
        if args[:2] == ("pane", "read"):
            return {"raw": self.screen}
        return {}

    def keys(self):
        return [c[2:] for c in self.calls if c[:2] == ("pane", "send-keys")]


def edit(dest):
    return EDIT_SCREEN.format(dest="\n".join("  " + d for d in dest.splitlines()))


class ParseEditTest(unittest.TestCase):
    def test_pilot7_screen_recognized(self):
        p = approvals.parse_prompt(PILOT7_SCREEN)
        self.assertIsNotNone(p, "Pilot 7 的檔案編輯提示必須被辨識")
        self.assertEqual(p["type"], "edit")
        self.assertEqual(p["paths"], [PILOT7_PATH])

    def test_wrapped_destination_joined(self):
        p = approvals.parse_prompt(edit("/ws/.worktree/fix-157-x/herdr-tracks/use/\nlong_name_module.py"))
        self.assertEqual(p["paths"], ["/ws/.worktree/fix-157-x/herdr-tracks/use/long_name_module.py"])

    def test_multiple_destinations(self):
        p = approvals.parse_prompt(edit("/ws/.worktree/fix-157-x/a.py\n/ws/.box/b.md"))
        self.assertEqual(p["paths"], ["/ws/.worktree/fix-157-x/a.py", "/ws/.box/b.md"])

    def test_destination_on_same_line(self):
        scr = EDIT_SCREEN.replace("Destination:\n{dest}", "Destination: /ws/.box/n.md")
        self.assertEqual(approvals.parse_prompt(scr)["paths"], ["/ws/.box/n.md"])

    def test_missing_destination_is_unparsed_edit(self):
        p = approvals.parse_prompt(edit(""))
        self.assertEqual((p["type"], p["paths"]), ("edit", []))


class DecideEditTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def d(self, paths, role="builder", ctx=CTX, cwd=CWD):
        return approvals.classify_prompt(self.pol, role, {"type": "edit", "paths": paths}, ctx, cwd)

    def test_pilot7_approved(self):
        v, why, cls, rule = approvals.classify_prompt(self.pol, "builder", approvals.parse_prompt(PILOT7_SCREEN), CTX, CWD)
        self.assertEqual(v, "approve", why)

    def test_inside_worktree_approved(self):
        self.assertEqual(self.d(["/ws/.worktree/fix-157-x/a.py", "/ws/.box/n.md"])[0], "approve")

    def test_relative_path_resolved_against_cwd(self):
        self.assertEqual(self.d(["herdr-tracks/a.py"])[0], "approve")
        self.assertEqual(self.d(["herdr-tracks/a.py"], cwd=None)[0], "reject")

    # ---- 繞過測試：皆預期拒絕 ----
    def test_outside_worktree_rejected(self):
        for p in ("/tmp/x.py", "/ws/src/herdr-tracks/use/approvals.py", "/ws/.worktree/other-1-y/a.py",
                  "/ws/.herdr-tracks/init.json"):
            self.assertEqual(self.d([p])[0], "reject", p)

    def test_any_outside_among_many_rejected(self):
        self.assertEqual(self.d(["/ws/.box/n.md", "/etc/hosts"])[0], "reject")

    def test_dotdot_escape_rejected(self):
        self.assertEqual(self.d(["/ws/.box/../src/herdr-tracks/x.py"])[0], "reject")
        self.assertEqual(self.d(["../../src/x.py"])[0], "reject")

    def test_symlink_escape_rejected(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        wt, out = os.path.join(root, "ws", ".worktree", "fix-1-x"), os.path.join(root, "outside")
        os.makedirs(wt)
        os.makedirs(out)
        os.symlink(out, os.path.join(wt, "link"))
        os.symlink(os.path.join(out, "f.txt"), os.path.join(wt, "dangling.txt"))
        ctx = {"worktree": wt, "box": os.path.join(root, "ws", ".box"), "ws": os.path.join(root, "ws")}
        self.assertEqual(self.d([os.path.join(wt, "ok.py")], ctx=ctx, cwd=wt)[0], "approve")
        self.assertEqual(self.d([os.path.join(wt, "link", "f.txt")], ctx=ctx, cwd=wt)[0], "reject")
        self.assertEqual(self.d([os.path.join(wt, "dangling.txt")], ctx=ctx, cwd=wt)[0], "reject")

    def test_unparsed_destination_rejected(self):
        self.assertEqual(self.d([])[0], "reject")
        self.assertEqual(self.d(["~other/x"])[0], "reject")

    def test_box_control_file_rejected(self):
        for p in ("/ws/.box/approvals-157.jsonl", "/ws/.box/lead-157.json", "/ws/.box/i157-codex-builder.task.md"):
            self.assertEqual(self.d([p])[0], "reject", p)

    def test_only_own_result_file_allowed(self):
        # 結果檔只放行發出提示的 agent 自己這一輪的（<agent>.<hash>.result.json，#348）；改別人的結果檔（例如偽造 review）一律拒絕
        self.assertEqual(self.d(["/ws/.box/i157-codex-reviewer.877481fe47d51fc9.result.json"])[0], "reject")
        no_agent = {k: v for k, v in CTX.items() if k != "agent"}
        self.assertEqual(self.d([PILOT7_PATH], ctx=no_agent)[0], "reject")

    def test_read_only_role_rejected(self):
        self.assertEqual(self.d(["/ws/.worktree/fix-157-x/a.py"], role="reviewer")[0], "reject")


class HandleEditTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, ignore_errors=True)
        self.audit = os.path.join(self.d, "approvals-157.jsonl")

    def run_handle(self, screen, kind="codex"):
        h = FakeHerdr(screen)
        res = approvals.handle(self.pol, "builder", kind, "i157-codex-builder", CTX, CWD, h, self.audit,
                               now="2026-12-05T00:00:00Z")
        return res, h

    def entries(self):
        with open(self.audit, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def test_pilot7_sends_y_once_and_logs(self):
        res, h = self.run_handle(PILOT7_SCREEN)
        self.assertEqual(res["action"], "approved", res)
        self.assertEqual(h.keys(), [("p9", "y")])   # 選 1；不選「don't ask again」（a）
        e = self.entries()[-1]
        self.assertEqual((e["type"], e["action"]), ("edit", "approved"))
        self.assertIn("i157-codex-builder", e["target"])

    def test_outside_sends_esc_with_alternative(self):
        res, h = self.run_handle(edit("/ws/src/herdr-tracks/x.py"))
        self.assertEqual(res["action"], "rejected")
        self.assertEqual(h.keys(), [("p9", "esc")])
        self.assertIn("worktree", self.entries()[-1]["basis"])

    def test_non_codex_kind_never_presses(self):
        res, h = self.run_handle(PILOT7_SCREEN, kind="claude")
        self.assertNotEqual(res["action"], "approved")
        self.assertNotIn(("p9", "4"), h.keys())


class ConsistencyTest(unittest.TestCase):
    """lead_run 的 blocked 歸類（herdr_drive.classify_block）與 approvals 共用同一個提示辨識函式。"""

    SCREENS = (PILOT7_SCREEN, CODEX_CMD_SCREEN, CLAUDE_READ_SCREEN, TRUST_SCREEN)

    def test_same_recognizer(self):
        self.assertIs(getattr(hd, "parse_prompt", None), approvals.parse_prompt)

    def test_every_approval_blocked_screen_recognized_by_approvals(self):
        for scr in self.SCREENS + (edit("/ws/.box/a.md"), edit("")):
            reason = hd.classify_block(scr)["reason"]
            self.assertNotEqual(reason, "unknown", scr)
            if reason in ("approval_prompt", "outside_cwd", "trust_folder"):
                self.assertIsNotNone(approvals.parse_prompt(scr), scr)

    def test_edit_and_command_prompts_are_approval_prompts(self):
        self.assertEqual(hd.classify_block(PILOT7_SCREEN)["reason"], "approval_prompt")
        self.assertEqual(hd.classify_block(CODEX_CMD_SCREEN)["reason"], "approval_prompt")
        self.assertIn("approvals.py", hd.classify_block(PILOT7_SCREEN)["hint"])


class LeadRunConsistencyTest(unittest.TestCase):
    """lead_run 只在 approvals 認得的畫面給 approve_cmd；認不得的 blocked 以 needs-coordinator 上報（#380），不再陷入結束碼 4 的循環。"""

    LOGIN = "Please sign in to continue. Run `login` to authenticate."

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def waiting(self, screen, reason="unknown", hint="補法提示"):
        """approvals 認得的畫面 → Waiting（附 approve_cmd）；認不得的 → WorkerNeedsHuman（#380：不交給使用者，needs-coordinator 上報）。"""
        r, drive, _ = test_lead_run.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", (3, {"status": "blocked", "reason": reason, "hint": hint, "screen": screen}))
        with self.assertRaises((lead_run.Waiting, lead_run.WorkerNeedsHuman)) as cm:
            r._builder()
        return cm.exception

    def test_pilot7_screen_gets_approve_cmd(self):
        self.assertIn("approvals.py handle", self.waiting(PILOT7_SCREEN, "approval_prompt").approve_cmd)

    def test_unrecognized_screen_escalates_with_hint(self):
        for scr in ("s", self.LOGIN, ""):
            w = self.waiting(scr, hint="先登入")
            self.assertIsInstance(w, lead_run.WorkerNeedsHuman, scr)
            self.assertIn("先登入", str(w))

    def test_approve_cmd_only_for_screens_approvals_recognizes(self):
        for scr in ConsistencyTest.SCREENS + (edit("/ws/.box/a.md"), edit(""), "s", self.LOGIN):
            w = self.waiting(scr)
            recognized = approvals.parse_prompt(scr) is not None
            self.assertEqual(isinstance(w, lead_run.Waiting) and w.approve_cmd is not None, recognized, scr)


if __name__ == "__main__":
    unittest.main()
