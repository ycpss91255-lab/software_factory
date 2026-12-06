"""核准政策的接線（#205）：啟動參數、policy 禁止手動 send-keys、lead 的稽核段落、blocked 時給 lead 的指令。"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import herdr_drive  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import test_lead  # noqa: E402
import test_lead_run  # noqa: E402


class StartArgsTest(unittest.TestCase):
    def test_codex_gets_add_dir_after_policy_flags(self):
        a = herdr_drive.start_args("codex", "n", add_dirs=["/ws/src/.git"])
        self.assertEqual(a[:5], ["-s", "workspace-write", "-a", "on-request", "--no-daemon"])
        self.assertEqual(a[-2:], ["--add-dir", "/ws/src/.git"])

    def test_claude_gets_add_dir(self):
        a = herdr_drive.start_args("claude", "n", add_dirs=["/ws/src/.git"])
        self.assertIn("--add-dir", a)
        self.assertEqual(a[a.index("--add-dir") + 1], "/ws/src/.git")

    def test_agy_gets_add_dir_for_box(self):
        # agy 1.5.25 起有 --add-dir（可重複）：builder 寫 <ws>/.box 不再跳「outside workspace」核准畫面（#410）
        a = herdr_drive.start_args("agy", "n", add_dirs=["/ws/src/.git", "/ws/.box"])
        self.assertEqual(a, ["--add-dir", "/ws/src/.git", "--add-dir", "/ws/.box"])

    def test_agy_default_has_no_args(self):
        self.assertEqual(herdr_drive.start_args("agy", "n"), [])

    def test_default_unchanged(self):
        self.assertEqual(herdr_drive.start_args("codex", "n"), ["-s", "workspace-write", "-a", "on-request", "--no-daemon"])
        self.assertEqual(herdr_drive.start_args("claude", "n"), ["--permission-mode", "auto", "-n", "n", *herdr_drive.NO_SUGGEST_ARGS])

    def test_never_adds_bypass_flags(self):
        for kind in ("claude", "codex", "agy"):
            a = " ".join(herdr_drive.start_args(kind, "n", add_dirs=["/x"]))
            self.assertNotIn("dangerously", a)
            self.assertNotIn("bypass", a)
            self.assertNotIn("never", a.split())
            self.assertNotIn("yolo", a)
            self.assertNotIn("skip-permissions", a)
            self.assertNotIn("--mode", a.split())

    def test_codex_always_runs_without_daemon(self):
        for kw in ({}, {"model": "gpt-5"}, {"add_dirs": ["/ws/src/.git", "/ws/.box"]}, {"worker": True}):
            a = herdr_drive.start_args("codex", "n", **kw)
            self.assertIn("--no-daemon", a, kw)
            self.assertEqual(a.count("--no-daemon"), 1, kw)
            self.assertEqual(a[a.index("-a") + 1], "on-request", kw)
            self.assertEqual(a[a.index("-s") + 1], "workspace-write", kw)
            self.assertNotIn("--dangerously-bypass-approvals-and-sandbox", a, kw)

    def test_no_daemon_only_for_codex(self):
        for kind in ("claude", "agy"):
            self.assertNotIn("--no-daemon", herdr_drive.start_args(kind, "n", add_dirs=["/x"]))

    def test_cli_has_repeatable_add_dir(self):
        src = open(os.path.join(HERE, "..", "use", "herdr_drive.py"), encoding="utf-8").read()
        self.assertIn('"--add-dir"', src)


class PolicyDeniesManualKeysTest(unittest.TestCase):
    CTX = {"worktree": "/w/p_ws/.worktree/feat-1-x", "box": "/w/p_ws/.box", "ws": "/w/p_ws", "skill": "/s", "config_dir": "/c"}

    def test_send_keys_denied_for_every_role(self):
        pol = policy.load()
        for role in ("lead", "builder", "coordinator", "supervisor"):
            v, why = policy.decide_command(pol, role, "herdr pane send-keys p9 y", self.CTX, self.CTX["worktree"])
            self.assertEqual(v, "deny", role)
            self.assertIn("approvals.py", why)

    def test_approvals_script_is_allowed(self):
        pol = policy.load()
        v, _ = policy.decide_command(pol, "lead", "python3 /t/herdr-tracks/use/approvals.py handle --agent a --kind codex --role builder",
                                     self.CTX, self.CTX["worktree"])
        self.assertEqual(v, "allow")

    def test_other_herdr_commands_still_allowed(self):
        pol = policy.load()
        ctx = {**self.CTX, "issue": "1"}   # herdr 指令的範圍由 HERDR_TRACKS_ISSUE 約定判定（#254）
        v, _ = policy.decide_command(pol, "lead", "herdr agent list", ctx, ctx["worktree"])
        self.assertEqual(v, "allow")


class LeadAuditTest(unittest.TestCase):
    def test_final_comment_includes_audit_section(self):
        io = test_lead.FakeIO([test_lead.OK])
        io.audit_section = lambda issue: "## 核准紀錄\n共 1 次：批准 1、拒絕 0、上報 0\n"
        lead.run_issue(7, io)
        body = io.comments[-1]
        self.assertIn("## 核准紀錄", body)
        self.assertEqual(test_lead.handoff.check_comment(body), [])

    def test_no_audit_section_when_io_has_none_or_empty(self):
        io = test_lead.FakeIO([test_lead.OK])
        lead.run_issue(7, io)
        self.assertNotIn("核准紀錄", io.comments[-1])
        io2 = test_lead.FakeIO([test_lead.OK])
        io2.audit_section = lambda issue: ""
        lead.run_issue(7, io2)
        self.assertNotIn("核准紀錄", io2.comments[-1])

    def test_audit_failure_does_not_break_completion(self):
        io = test_lead.FakeIO([test_lead.OK])

        def boom(issue):
            raise OSError("disk")
        io.audit_section = boom
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "done")

    def test_prompt_tells_lead_to_use_approvals_not_send_keys(self):
        p = lead.prompt(7, "/c.toml", cmd="python3 lead_run.py --issue 7")
        self.assertIn("approve_cmd", p)
        self.assertIn("approvals.py", p)
        self.assertNotIn("單次批准準則", p)


class RunnerWiringTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))

    def test_builder_step_passes_add_dir_for_common_git_dir(self):
        r, drive, _ = test_lead_run.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        drive.on("builder", test_lead_run.ok(test_lead_run.GOOD_BUILD))
        r._builder()
        argv = drive.calls[0]
        self.assertIn("--add-dir", argv)
        self.assertEqual(argv[argv.index("--add-dir") + 1], os.path.join(r.ws, "src", ".git"))

    def test_review_step_has_no_add_dir(self):
        r, drive, _ = test_lead_run.make(self.tmp)
        drive.on("review", test_lead_run.ok(test_lead_run.finding("spec")))
        r._step(r.reviewer_name("spec"), "claude", "rev", "review", "t", test_lead_run.lead_run.FIND_SCHEMA)
        self.assertNotIn("--add-dir", drive.calls[0])

    def test_blocked_waiting_carries_approve_cmd(self):
        r, drive, _ = test_lead_run.make(self.tmp)
        os.makedirs(r.wt_path, exist_ok=True)
        scr = "Would you like to run the following command?\n\n  $ python3 -m unittest\n\n› 1. Yes, proceed (y)\n"
        drive.on("builder", (3, {"status": "blocked", "reason": "approval_prompt", "hint": "h", "screen": scr}))
        with self.assertRaises(lead_run.Waiting) as cm:
            r._builder()
        cmd = cm.exception.approve_cmd
        self.assertIn("approvals.py handle", cmd)
        self.assertIn(f"--agent {r.builder_name()}", cmd)
        self.assertIn("--role builder", cmd)
        self.assertIn(f"--worktree {r.wt_path}", cmd)
        self.assertIn("--audit-file", cmd)
        self.assertNotIn("ghp_", cmd)

    def test_audit_file_under_box_and_bind_sets_audit_section(self):
        r, _, _ = test_lead_run.make(self.tmp)
        self.assertEqual(r.audit_file, os.path.join(r.box, "approvals-7.jsonl"))
        io = test_lead_run.FakeIO()
        r.bind(io)
        self.assertEqual(io.audit_section(7), "")   # 沒有紀錄檔 → 空字串


class MainOutputTest(unittest.TestCase):
    def test_waiting_json_has_approve_cmd(self):
        src = open(os.path.join(HERE, "..", "use", "lead_run.py"), encoding="utf-8").read()
        self.assertIn('"approve_cmd"', src)


if __name__ == "__main__":
    unittest.main()
