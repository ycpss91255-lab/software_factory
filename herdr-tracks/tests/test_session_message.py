"""lead 以 session message 固定格式通知 coordinator（#380）。

強制方式：程式＋政策。
- 設定檔：lead（[roles] supervise）與 coordinator（[coordinator] cli）限 claude；[coordinator] name 檢查格式；dispatch 沒有 name 拒絕。
- 上報行：lead._escalate 先寫決策請求留言，再以留言連結組出 `<標籤> #<n> <留言連結>`；lead_run 在結果 JSON 後輸出這一行，done 不輸出。
- 工具：session_message.py 組出並記錄在 issue；收件者限 coordinator 或其他 issue 的 lead。
- 下層：herdr_drive 啟動的 claude 拿掉 SendMessage；政策擋下層執行 session_message.py、lead 以 herdr 傳訊給 coordinator。
繞過測試：lead 設為 codex（設定錯誤）、上報行缺連結（失敗）、lead 以 herdr 傳訊給 coordinator（政策拒絕）。
抓不到：claude 版本是否支援 session message、lead 是否真的送出（由 forge 狀態兜底）。
"""
import io
import json
import os
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
from init_helpers import complete_marker  # noqa: E402
import approvals  # noqa: E402
import coordinator  # noqa: E402
import herdr_drive  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import policy  # noqa: E402
import report  # noqa: E402
import roles  # noqa: E402
import session_message  # noqa: E402

ISSUE_URL = "https://github.com/o/r/issues/7"
CMT = ISSUE_URL + "#issuecomment-123"
BASE_CFG = ('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
            '%s[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\nlead="lead-acct"\nbuilder="bld"\ntest_writer="tw"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n')


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class FakeIO:
    def __init__(self, comment_url=CMT, has=False, existing=""):
        self.log, self.comment_url, self.has, self.existing = [], comment_url, has, existing

    def issue_url(self, issue):
        return f"https://github.com/o/r/issues/{issue}"

    def comment(self, issue, body):
        self.log.append(("comment", issue, body))
        return self.comment_url

    def add_label(self, issue, label):
        self.log.append(("label", issue, label))

    def has_comment(self, issue, thash):
        return self.has

    def has_label(self, issue, label):
        return False

    def escalation_comment_url(self, issue, thash):
        return self.existing


class LineFormatTest(unittest.TestCase):
    def test_escalation_labels_format(self):
        for label in ("needs-coordinator", "needs-decision", "needs-info", "ready-for-human", "cross-issue"):
            with self.subTest(label=label):
                self.assertEqual(report.format_session_message(label, 7, CMT), f"{label} #7 {CMT}")

    def test_done_and_unknown_types_rejected(self):
        for label in ("done", "blocked", "needs-human", ""):
            with self.subTest(label=label), self.assertRaises(ValueError):
                report.format_session_message(label, 7, CMT)

    def test_missing_or_wrong_link_rejected(self):
        for url in ("", None, ISSUE_URL, "https://github.com/o/r/issues/8#issuecomment-1", "not a url",
                    CMT + " extra"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                report.format_session_message("needs-info", 7, url)

    def test_parse_only_accepts_exact_format(self):
        self.assertEqual(report.parse_session_message(f"needs-info #7 {CMT}"), ("needs-info", 7, CMT))
        for line in (f"done #7 {CMT}", f"needs-info #7 {ISSUE_URL}", f"請看 needs-info #7 {CMT}", f"needs-info #7 {CMT} 謝謝",
                     "needs-info #7", ""):
            with self.subTest(line=line):
                self.assertIsNone(report.parse_session_message(line))


class ConfigTest(unittest.TestCase):
    def test_defaults_pass(self):
        self.assertEqual(roles.load_roles({})["supervise"], "claude")
        self.assertIsNone(roles.coordinator_session({}))   # 不猜預設名稱（#380）：派工時必填

    def test_lead_cli_must_be_claude(self):
        for agent in ("codex", "agy", "openai"):
            with self.subTest(agent=agent), self.assertRaises(ValueError) as cm:
                roles.load_roles({"roles": {"supervise": agent}})
            self.assertIn("session message", str(cm.exception))

    def test_coordinator_cli_must_be_claude(self):
        roles.load_roles({"coordinator": {"cli": "claude-code", "name": "main"}})
        with self.assertRaises(ValueError):
            roles.load_roles({"coordinator": {"cli": "codex"}})
        with self.assertRaises(ValueError):
            roles.load_roles({"coordinator": {"model": "x"}})

    def test_coordinator_name_validated(self):
        self.assertEqual(roles.coordinator_session({"coordinator": {"name": "main-coord"}}), "main-coord")
        for bad in ("i7-claude-lead", "i12", "has space", "-x", "a;b", 7, ""):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                roles.coordinator_session({"coordinator": {"name": bad}})

    def test_resolve_all_exposes_coordinator(self):
        self.assertEqual(roles.resolve_all({"coordinator": {"name": "main"}})["coordinator"], "main")

    def run_lead_run(self, extra):
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BASE_CFG.replace('supervise="claude"', extra) % "")
        complete_marker(tmp)
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--dry-run"])
        return rc, buf.getvalue()

    def test_bypass_lead_as_codex_is_config_error(self):
        rc, out = self.run_lead_run('supervise="codex"')
        self.assertEqual(rc, 1)
        self.assertIn("claude", json.loads(out)["error"])


class DispatchTest(unittest.TestCase):
    def go(self, coord_table):
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BASE_CFG % coord_table)
        complete_marker(tmp + "/p_ws")
        seen = {}

        def launcher(issue, config_path, workspace, cwd, gh_user, **kw):
            seen.update(kw)
            return f"i{issue}-claude-lead"
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["dispatch", "--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws",
                                   "--cwd", tmp, "--state", os.path.join(tmp, "s.json")], launcher=launcher, now=1)
        return rc, buf.getvalue(), seen

    def test_dispatch_passes_coordinator_name_to_launcher(self):
        rc, _, seen = self.go('[coordinator]\nname="main"\n')
        self.assertEqual(rc, 0)
        self.assertEqual(seen["coordinator"], "main")

    def test_dispatch_without_name_is_config_error(self):
        rc, out, seen = self.go("")
        self.assertEqual(rc, 1)
        self.assertIn("[coordinator] name", json.loads(out)["error"])
        self.assertEqual(seen, {})

    def test_launch_without_name_refuses_before_herdr(self):
        calls = []
        with self.assertRaises(ValueError) as cm:
            lead.launch(7, "cfg.toml", "w1", "/w/src", "acct", herdr=lambda *a: calls.append(a) or {}, box=_paths.tmpdir())
        self.assertIn("[coordinator] name", str(cm.exception))
        self.assertEqual(calls, [])

    def test_deprecated_coordinator_flag_points_to_config_key(self):
        from contextlib import redirect_stderr
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BASE_CFG % '[coordinator]\nname="main"\n')
        complete_marker(tmp + "/p_ws")
        complete_marker(tmp)
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            coordinator.main(["dispatch", "--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                              "--state", os.path.join(tmp, "s.json"), "--coordinator", "x"],
                             launcher=lambda *a, **k: "i7-claude-lead", now=1)
            lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp, "--cwd", tmp, "--dry-run",
                           "--coordinator", "x"])
        text = err.getvalue()
        self.assertEqual(text.count("[coordinator] name"), 2, text)
        self.assertNotIn("lead 不回傳 coordinator", text)

    def test_dispatch_rejects_bad_name(self):
        rc, out, seen = self.go('[coordinator]\nname="i9-claude-lead"\n')
        self.assertEqual(rc, 1)
        self.assertIn("[coordinator] name", json.loads(out)["error"])
        self.assertEqual(seen, {})

    def test_dispatch_rejects_non_claude_coordinator(self):
        rc, out, _ = self.go('[coordinator]\nname="main"\ncli="agy"\n')
        self.assertEqual(rc, 1)


class EscalateLineTest(unittest.TestCase):
    def test_escalation_writes_request_then_line_with_comment_link(self):
        fio = FakeIO()
        res = lead._escalate(7, fio, {"kind": "coordinator_decision", "question": "停在上限"})
        self.assertEqual(fio.log[0][0], "comment")
        self.assertEqual(res["session_message"], f"needs-coordinator #7 {CMT}")

    def test_rerun_reuses_existing_comment_link(self):
        fio = FakeIO(has=True, existing=CMT)
        res = lead._escalate(7, fio, {"kind": "needs_decision", "question": "選 A 或 B"})
        self.assertFalse([x for x in fio.log if x[0] == "comment"])
        self.assertEqual(res["session_message"], f"needs-decision #7 {CMT}")

    def test_no_comment_link_no_line(self):
        for fio in (FakeIO(comment_url=""), FakeIO(comment_url=ISSUE_URL), FakeIO(has=True, existing="")):
            with self.subTest():
                res = lead._escalate(7, fio, {"kind": "unrecoverable", "question": "登入"})
                self.assertNotIn("session_message", res)

    def test_done_has_no_line(self):
        res = lead.close_team(7, FakeIO(), "merged", 12, "abc1234", False)
        self.assertEqual(res["status"], "done")
        self.assertNotIn("session_message", res)


class LeadIOLookupTest(unittest.TestCase):
    """重跑沒有重貼時，以 task_hash 找回既有上報留言的連結（只讀 gh issue view）。"""

    def test_finds_latest_matching_escalation_url(self):
        import handoff
        import lead_io

        def body(th):
            return handoff.render("決策請求", lead._block(7, "blocked", None, "", [], ["q"], "等待", th))
        comments = [{"author": "lead-acct", "body": body("esc-a"), "url": ISSUE_URL + "#issuecomment-1"},
                    {"author": "lead-acct", "body": "其他留言", "url": ISSUE_URL + "#issuecomment-2"},
                    {"author": "lead-acct", "body": body("esc-a"), "url": ISSUE_URL + "#issuecomment-3"},
                    {"author": "lead-acct", "body": body("esc-b"), "url": ISSUE_URL + "#issuecomment-4"}]
        calls = []

        def run(cmd, env=None):
            calls.append(cmd)
            if cmd[:3] == ["gh", "auth", "token"]:
                return 0, "tok"
            if cmd[:3] == ["gh", "api", "user"]:
                return 0, "lead-acct"
            return 0, json.dumps(comments)
        fio = lead_io.LeadIO("o/r", "lead-acct", run=run)
        self.assertEqual(fio.escalation_comment_url(7, "esc-a"), ISSUE_URL + "#issuecomment-3")
        self.assertEqual(fio.escalation_comment_url(7, "esc-z"), "")
        self.assertTrue(all("view" in c for c in calls if c[1] == "issue"))


class StdoutTest(unittest.TestCase):
    def out(self, res):
        buf = io.StringIO()
        with redirect_stdout(buf):
            lead_run.emit_result(res)
        return buf.getvalue().splitlines()

    def test_escalation_prints_json_then_fixed_line(self):
        line = f"needs-info #7 {CMT}"
        lines = self.out({"status": "needs-decision", "report": "x", "session_message": line})
        self.assertEqual(json.loads(lines[0])["status"], "needs-decision")
        self.assertEqual(lines[1:], [line])

    def test_done_prints_only_json(self):
        self.assertEqual(len(self.out({"status": "done", "report": "done #7 u", "session_message": f"needs-info #7 {CMT}"})), 1)

    def test_bypass_line_without_link_not_printed(self):
        self.assertEqual(len(self.out({"status": "blocked", "report": "x", "session_message": "needs-info #7"})), 1)
        self.assertEqual(len(self.out({"status": "blocked", "report": "x"})), 1)


class MainEndToEndTest(unittest.TestCase):
    """lead_run.main：上報時 issue 上已有決策請求，stdout 第二行是固定格式；done 只有 JSON。"""

    def run_main(self, outcome):
        from contextlib import redirect_stderr
        from unittest import mock
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BASE_CFG % '[workspace]\ndefault_branch="main"\n')
        fio = FakeIO()

        def fake_run(issue, io_, *a, **k):
            if outcome == "done":
                return lead.close_team(issue, fio, "merged", 12, "abc1234", False)
            return lead._escalate(issue, fio, {"kind": "needs_decision", "question": "選 A 或 B"})
        out = io.StringIO()
        with mock.patch.object(lead_run, "src_trust_block", return_value=None), \
                mock.patch.object(lead_run.Runner, "bind", lambda self, io_: None), \
                mock.patch.object(lead_run.lead, "run_issue_safe", fake_run), \
                redirect_stdout(out), redirect_stderr(io.StringIO()):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                                "--no-behavior"], run=lambda *a, **k: (0, "main", ""))
        return rc, out.getvalue().splitlines(), fio

    def test_escalation_stdout_has_fixed_line_after_request_recorded(self):
        rc, lines, fio = self.run_main("escalate")
        self.assertEqual(rc, lead_run.exit_code("needs-decision"))
        self.assertEqual(json.loads(lines[0])["status"], "needs-decision")
        self.assertEqual(lines[1:], [f"needs-decision #7 {CMT}"])
        self.assertTrue([x for x in fio.log if x[0] == "comment" and "決策請求" in x[2]])

    def test_done_stdout_only_json(self):
        rc, lines, _ = self.run_main("done")
        self.assertEqual(rc, 0)
        self.assertEqual(len(lines), 1)


class ToolTest(unittest.TestCase):
    def compose(self, **kw):
        args = dict(kind="needs-coordinator", issue=7, to="main", coordinator="main", io=FakeIO(), text="builder 的信任提示")
        args.update(kw)
        return session_message.compose(**args), args["io"]

    def test_text_is_recorded_then_line_composed(self):
        out, fio = self.compose()
        self.assertEqual(out, {"to": "main", "message": f"needs-coordinator #7 {CMT}"})
        self.assertEqual(fio.log[0][0], "comment")
        self.assertIn("builder 的信任提示", fio.log[0][2])
        self.assertIn(("label", 7, "needs-coordinator"), fio.log)

    def test_cross_issue_to_other_lead(self):
        out, fio = self.compose(kind="cross-issue", to="i9-claude-lead", text="與 #9 改同一檔")
        self.assertEqual(out["message"], f"cross-issue #7 {CMT}")
        self.assertFalse([x for x in fio.log if x[0] == "label"])

    def test_existing_comment_url_only_validated(self):
        out, fio = self.compose(text=None, comment_url=CMT)
        self.assertEqual(out["message"], f"needs-coordinator #7 {CMT}")
        self.assertEqual(fio.log, [])

    def test_recipients_restricted(self):
        for kw in ({"to": "i7-claude-lead", "kind": "cross-issue"}, {"to": "i9-claude-lead"},
                   {"to": "i9-codex-builder", "kind": "cross-issue"}, {"to": "user"}, {"coordinator": None},
                   {"kind": "done"}):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                self.compose(**kw)

    def test_bypass_missing_link_fails_and_private_text_rejected(self):
        for kw in ({"text": None, "comment_url": ISSUE_URL}, {"io": FakeIO(comment_url="")},
                   {"text": "見 /ho" + "me/someone/log"}, {"text": "  "}):
            with self.subTest(kw=str(kw)[:40]), self.assertRaises(ValueError):
                self.compose(**kw)

    def test_cli_prints_json_and_line(self):
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write(BASE_CFG % '[coordinator]\nname="main"\n')
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = session_message.main(["--config", p, "--issue", "7", "--type", "needs-info", "--to", "main",
                                       "--comment-url", CMT])
        lines = buf.getvalue().splitlines()
        self.assertEqual(rc, 0)
        self.assertEqual(json.loads(lines[0])["to"], "main")
        self.assertEqual(lines[1], f"needs-info #7 {CMT}")


class LeadPromptTest(unittest.TestCase):
    def test_prompt_names_coordinator_and_fixed_line(self):
        for text in (lead.prompt(7, "/c.toml", coordinator="main"), lead.prompt(7, "/c.toml", cmd="python3 -I x", coordinator="main")):
            with self.subTest(text=text[:20]):
                self.assertIn("SendMessage", text)
                self.assertIn("`main`", text)
                self.assertIn("<標籤> #<n> <留言連結>", text)
                self.assertIn("done 不送", text)
                self.assertIn("不得以 herdr", text)
                self.assertNotIn("上報給使用者", text)

    def test_blocked_without_approve_cmd_means_wait_and_rerun(self):
        text = lead.prompt(7, "/c.toml", cmd="python3 -I x", coordinator="main")
        self.assertIn("沒有 approve_cmd", text)
        self.assertIn("稍候", text)

    def test_approvals_exit_3_keeps_major_list_for_humans(self):
        text = lead.prompt(7, "/c.toml", cmd="python3 -I x", coordinator="main")
        self.assertIn("重大清單", text)
        self.assertIn("ready-for-human", text)
        self.assertIn("needs-coordinator", text)


class WorkerTest(unittest.TestCase):
    def test_worker_claude_cannot_send_message(self):
        args = herdr_drive.start_args("claude", "i7-claude-review-spec", worker=True)
        i = args.index("--disallowedTools")
        self.assertIn("SendMessage", args[i + 1])
        self.assertTrue(args[i + 2].startswith("-"))   # 多值選項由下一個旗標結束，不吞掉後面的參數
        self.assertNotIn("--disallowedTools", herdr_drive.start_args("claude", "i7-claude-lead"))

    def test_hints_do_not_ask_user_to_operate_worker_pane(self):
        hints = [h for _, _, h in herdr_drive.BLOCK_RULES] + [herdr_drive.INPUT_HINT]
        for h in hints:
            with self.subTest(h=h[:20]):
                self.assertIn("needs-coordinator", h)
                for bad in ("使用者在 pane", "由使用者單次批准", "請在 pane 內"):
                    self.assertNotIn(bad, h)
        v, why, _, _ = approvals.classify_prompt(policy.load(), "builder", {"type": "trust"}, {})
        self.assertEqual(v, "escalate")
        self.assertIn("needs-coordinator", why)

    def test_worker_task_rules_forbid_messaging(self):
        import inspect
        src = inspect.getsource(lead_run.Runner._rules)
        self.assertIn("不得傳 session message（SendMessage）", src)

    def runner(self, screens, reason="unknown"):
        r = lead_run.Runner.__new__(lead_run.Runner)
        r.box, r.n, r.ws, r.cwd, r.wt_path = _paths.tmpdir(), 7, "/w", "/w", "/w/wt"
        r.driver, r.workspace, r.settings = "d", "w1", {}
        r.now = 1000.0
        r.clock = lambda: r.now
        it = iter(screens)
        r.drive = lambda argv: (3, json.dumps({"reason": reason, "hint": "補法", "screen": next(it)}))
        return r

    def step(self, r):
        return r._step("i7-claude-review-spec", "claude", "rev", "review", "t", {})

    def test_recognised_human_screen_escalates_immediately(self):
        for reason in ("trust_folder", "login_required", "outside_cwd"):
            with self.subTest(reason=reason):
                r = self.runner(["Please sign in to continue"], reason)
                with self.assertRaises(lead_run.WorkerNeedsHuman) as cm:
                    self.step(r)
                self.assertIsInstance(cm.exception, lead_run.DriveFailed)   # verify／fix 以 coordinator_decision 上報
                self.assertIn("不請使用者操作下層 pane", str(cm.exception))

    def test_unrecognised_screen_waits_then_escalates_when_it_persists(self):
        r = self.runner(["奇怪的畫面"] * 3)
        with self.assertRaises(lead_run.Waiting) as cm:   # 第一次看到：可能是啟動或重繪中的暫時畫面
            self.step(r)
        self.assertIsNone(cm.exception.approve_cmd)
        r.now += lead_run.UNRECOGNISED_GRACE_S - 1
        with self.assertRaises(lead_run.Waiting):
            self.step(r)
        r.now += 1
        with self.assertRaises(lead_run.WorkerNeedsHuman):   # 同一畫面持續達上限
            self.step(r)

    def test_changed_unrecognised_screen_restarts_the_clock(self):
        r = self.runner(["畫面 A", "畫面 B", "畫面 B  \n"])
        with self.assertRaises(lead_run.Waiting):
            self.step(r)
        r.now += lead_run.UNRECOGNISED_GRACE_S
        with self.assertRaises(lead_run.Waiting):   # 換了畫面：重新計時
            self.step(r)
        r.now += lead_run.UNRECOGNISED_GRACE_S
        with self.assertRaises(lead_run.WorkerNeedsHuman):   # 只差行尾空白視為同一畫面
            self.step(r)

    def test_grace_is_bounded_constant(self):
        self.assertGreaterEqual(lead_run.UNRECOGNISED_GRACE_S, 60)


class PolicyTest(unittest.TestCase):
    CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "issue": "7",
           "herdr_ids": ["w4:tH", "w4:pA"]}

    def d(self, cmd, role):
        return policy.decide_command(policy.load(), role, cmd, self.CTX, self.CTX["worktree"])[0]

    def test_bypass_lead_messages_coordinator_via_herdr_denied(self):
        for cmd in ("herdr agent prompt main 'needs-info #7 x'", "herdr pane send-text w1:pC 'needs-info #7 x'",
                    "herdr agent prompt i9-claude-lead 'cross-issue'"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd, "lead"), "deny")

    def test_session_message_tool_only_for_lead(self):
        cmd = "python3 -I /s/herdr-tracks/use/session_message.py --config c --issue 7 --type needs-info --to main --text x"
        self.assertEqual(self.d(cmd, "lead"), "allow")
        for role in ("builder", "tester", "reviewer", "researcher"):
            with self.subTest(role=role):
                self.assertEqual(self.d(cmd, role), "deny")
                self.assertEqual(self.d("X=1 " + cmd, role), "deny")


if __name__ == "__main__":
    unittest.main()
