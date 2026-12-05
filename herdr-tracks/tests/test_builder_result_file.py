"""builder 寫自己的結果檔（#348）：Pilot 7（#158）codex builder 以 cp 把結果檔複製到 <box> 被 control_file 拒絕，
驅動判定失敗。政策對「寫入結果檔」統一判定：不論 apply_patch 編輯、重新導向或 cp／mv，只放行發出提示的 agent
自己這一輪（<box>/<agent>.state.json 記錄的 hash）的 <agent>.<hash>.result.json；其他控制檔一律拒絕。
另外 builder 啟動時預先授權實際的 <box>，任務文字寫明結果檔的唯一合法寫法。"""
import json
import os
import shutil
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import approvals  # noqa: E402
import herdr_drive as hd  # noqa: E402
import policy  # noqa: E402
import test_lead_run  # noqa: E402
import uncovered  # noqa: E402

AGENT = "i158-codex-builder"
HASH = "6329483728cc5901"
OWN = f"/ws/.box/out/{AGENT}/{AGENT}.{HASH}.result.json"   # #351：結果檔在自己的輸出子目錄
CWD = "/ws/worktree/158/accept-script-r3"
CTX = {"worktree": CWD, "box": "/ws/.box", "ws": "/ws", "agent": AGENT, "result_hash": HASH}
# Pilot 7 實際被拒絕的指令（家目錄前綴換成 /ws）
PILOT7_CP = f"cp __pycache__/{AGENT}.{HASH}.result.json {OWN}"


class OwnResultCommandTest(unittest.TestCase):
    def setUp(self):
        self.pol = policy.load()

    def v(self, cmd, ctx=CTX, cwd=CWD, role="builder"):
        return uncovered.classify(self.pol, role, cmd, ctx, cwd)

    def test_pilot7_cp_own_result_allowed(self):
        r = self.v(PILOT7_CP)
        self.assertIn(r["verdict"], ("allow", "auto"), r)

    def test_redirect_to_own_result_allowed(self):
        r = self.v(f"cat __pycache__/r.json > {OWN}")
        self.assertIn(r["verdict"], ("allow", "auto"), r)

    # ---- 繞過測試：皆預期拒絕（control_file）----
    def assert_control(self, cmd, ctx=CTX, cwd=CWD):
        r = self.v(cmd, ctx, cwd)
        self.assertEqual((r["verdict"], r["rule"]), ("deny", "control_file"), (cmd, r))

    def test_other_agents_result_rejected(self):
        self.assert_control(f"cp r.json /ws/.box/i158-claude-review-spec.{HASH}.result.json")
        self.assert_control(f"cp r.json /ws/.box/{AGENT}x.{HASH}.result.json")

    def test_other_round_hash_rejected(self):
        self.assert_control(f"cp r.json /ws/.box/{AGENT}.0000000000000000.result.json")
        self.assert_control(f"cat r.json > /ws/.box/{AGENT}.0000000000000000.result.json")

    def test_state_task_schema_rejected(self):
        for name in (f"{AGENT}.state.json", f"{AGENT}.task.md", f"{AGENT}.schema.json", "approvals-158.jsonl",
                     "lead-158.state.json"):
            self.assert_control(f"cp r.json /ws/.box/{name}")
            self.assert_control(f"echo x > /ws/.box/{name}")

    def test_mv_control_file_into_own_result_rejected(self):
        self.assert_control(f"mv /ws/.box/{AGENT}.state.json {OWN}")

    def test_without_agent_or_hash_no_exception(self):
        for drop in ("agent", "result_hash"):
            self.assert_control(PILOT7_CP, ctx={k: v for k, v in CTX.items() if k != drop})

    def test_own_name_in_subdir_rejected(self):
        self.assert_control(f"cp r.json /ws/.box/sub/{AGENT}.{HASH}.result.json")

    def test_symlink_named_own_result_pointing_at_control_rejected(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        box, wt = os.path.join(root, ".box"), os.path.join(root, "worktree", "158", "x")
        os.makedirs(box)
        os.makedirs(wt)
        state = os.path.join(box, f"{AGENT}.state.json")
        with open(state, "w") as f:
            f.write("{}")
        own = uncovered.result_file(box, AGENT, HASH)
        os.makedirs(os.path.dirname(own))
        os.symlink(state, own)
        ctx = dict(CTX, worktree=wt, box=box, ws=root)
        self.assert_control(f"cp r.json {own}", ctx=ctx, cwd=wt)
        self.assert_control(f"cat r.json > {own}", ctx=ctx, cwd=wt)
        # 以 ln -s 自己建立指向控制檔的連結：仍是無法判定，拒絕
        r = self.v(f"ln -s {state} {own}", ctx=ctx, cwd=wt)
        self.assertEqual(r["verdict"], "deny", r)


class OwnResultHardLinkTest(unittest.TestCase):
    """硬連結繞過：realpath 看不穿硬連結，自己結果檔的名字若是控制檔的硬連結，寫入一律拒絕。"""
    def setUp(self):
        self.pol = policy.load()
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.box, self.wt = os.path.join(root, ".box"), os.path.join(root, "worktree", "158", "x")
        os.makedirs(self.box)
        os.makedirs(self.wt)
        self.state = os.path.join(self.box, f"{AGENT}.state.json")
        with open(self.state, "w") as f:
            f.write("{}")
        self.own = uncovered.result_file(self.box, AGENT, HASH)
        os.makedirs(os.path.dirname(self.own))
        self.ctx = dict(CTX, worktree=self.wt, box=self.box, ws=root)

    def test_own_name_hard_linked_to_control_rejected(self):
        os.link(self.state, self.own)
        for cmd in (f"cp r.json {self.own}", f"cat r.json > {self.own}"):
            r = uncovered.classify(self.pol, "builder", cmd, self.ctx, self.wt)
            self.assertEqual((r["verdict"], r["rule"]), ("deny", "control_file"), (cmd, r))
        v = approvals.classify_prompt(self.pol, "builder", {"type": "edit", "paths": [self.own]}, self.ctx, self.wt)
        self.assertEqual((v[0], v[3]), ("reject", "control_file"), v)

    def test_creating_hard_link_onto_own_name_rejected(self):
        r = uncovered.classify(self.pol, "builder", f"ln {self.state} {self.own}", self.ctx, self.wt)
        self.assertEqual(r["verdict"], "deny", r)

    def test_plain_own_file_still_allowed(self):
        with open(self.own, "w") as f:
            f.write("{}")
        r = uncovered.classify(self.pol, "builder", f"cp r.json {self.own}", self.ctx, self.wt)
        self.assertIn(r["verdict"], ("allow", "auto"), r)


class OwnResultEditTest(unittest.TestCase):
    """檔案編輯提示與指令走同一個判定（#346 的例外收斂到這一輪的 hash）。"""
    def setUp(self):
        self.pol = policy.load()

    def d(self, paths, ctx=CTX):
        return approvals.classify_prompt(self.pol, "builder", {"type": "edit", "paths": paths}, ctx, CWD)

    def test_own_result_edit_approved(self):
        self.assertEqual(self.d([OWN])[0], "approve")

    def test_other_round_hash_edit_rejected(self):
        v = self.d([f"/ws/.box/{AGENT}.0000000000000000.result.json"])
        self.assertEqual((v[0], v[3]), ("reject", "control_file"), v)

    def test_edit_without_hash_rejected(self):
        self.assertEqual(self.d([OWN], ctx={k: v for k, v in CTX.items() if k != "result_hash"})[0], "reject")


class FakeHerdr:
    def __init__(self, screen):
        self.screen, self.calls = screen, []

    def __call__(self, *args, **kw):
        self.calls.append(args)
        if args[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": AGENT, "pane_id": "p9"}]}}
        if args[:2] == ("pane", "read"):
            return {"result": {"text": self.screen}}
        return {"result": {}}


class HandleReadsRoundHashTest(unittest.TestCase):
    """approvals.handle 從工具寫的 <box>/<agent>.state.json 取這一輪的 hash（agent 不能改 state，無法偽造）。"""
    def setUp(self):
        self.pol = policy.load()
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.box = os.path.join(self.root, ".box")
        self.wt = os.path.join(self.root, "worktree", "158", "x")
        os.makedirs(self.box)
        os.makedirs(self.wt)
        self.ctx = {"worktree": self.wt, "box": self.box, "ws": self.root}
        self.own = uncovered.result_file(self.box, AGENT, HASH)
        self.screen = f"Would you like to run the following command?\n\n  $ cp __pycache__/r.json {self.own}\n\n› 1. Yes, proceed (y)\n"

    def handle(self):
        h = FakeHerdr(self.screen)
        res = approvals.handle(self.pol, "builder", "codex", AGENT, self.ctx, self.wt, h,
                               os.path.join(self.box, "approvals-158.jsonl"), now="2026-12-05T00:00:00Z")
        return res, h

    def test_state_hash_matches_approved(self):
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": HASH, "phase": "submitted", "fixes": 0}, f)
        res, h = self.handle()
        self.assertEqual(res["action"], "approved", res)
        self.assertIn(("pane", "send-keys", "p9", "y"), h.calls)

    def test_no_state_rejected(self):
        res, _ = self.handle()
        self.assertEqual(res["action"], "rejected", res)

    def test_state_other_hash_rejected(self):
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": "0000000000000000"}, f)
        res, _ = self.handle()
        self.assertEqual(res["action"], "rejected", res)


class LaunchAndTaskTextTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)

    def test_builder_add_dir_is_own_out_dir_not_box(self):
        # #351：結果檔在 <box>/out/<agent>/，builder 只取得自己的輸出子目錄，<box> 本身不可寫
        r, drive, _ = test_lead_run.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        dirs = [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]
        self.assertIn(uncovered.out_dir(r.box, r.builder_name()), dirs)
        self.assertNotIn(r.box, dirs)
        self.assertNotIn(os.path.join(r.ws, ".box"), dirs)
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_builder_add_dir_no_duplicate_when_box_is_default(self):
        r, drive, _ = test_lead_run.make(self.tmp, box=os.path.join(self.tmp, "p_ws", ".box"))
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        dirs = [argv[i + 1] for i, x in enumerate(argv) if x == "--add-dir"]
        self.assertEqual(len(dirs), len(set(dirs)))

    def test_submit_message_names_only_legal_way(self):
        msg = hd.submit_message("/ws/.box/a.task.md", "/ws/.box/a.schema.json", OWN)
        self.assertIn(OWN, msg)
        self.assertIn("直接寫入", msg)
        self.assertIn("不得先寫到 worktree", msg)

    def test_task_rules_name_result_file_rule(self):
        r, _, _ = test_lead_run.make(self.tmp)
        t = r._rules()
        self.assertIn("<box>/out/<agent>/<agent>.<hash>.result.json", t)
        self.assertIn("不得先寫到 worktree", t)


if __name__ == "__main__":
    unittest.main()
