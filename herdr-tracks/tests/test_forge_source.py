"""lead 不回傳 coordinator，狀態一律以 forge 為準（#371）。

forge（GitHub／GitLab）上的交接留言與狀態標籤是唯一來源：lead 完成或上報只寫 forge，不寫事件檔、不呼叫 notify、
不以 herdr 傳訊給 coordinator；coordinator 的狀態表、status --refresh、看板與整組關閉都從 forge 唯讀判定。
全部以假 gh 快照、假 herdr 測試，不連 GitHub 與 herdr。

抓得到：標籤或交接留言判讀錯誤、done 判定錯誤（含非 lead 帳號偽造的交接留言）、forge 讀取寫入類指令、
lead 端殘留 notify／事件檔／對 coordinator 的回傳、lead agent 以 herdr agent prompt 傳訊給 coordinator。
抓不到：forge API 延遲（看板以快取吸收）；lead agent 改用政策未涵蓋的其他管道（由政策的「未涵蓋即拒絕」處理）。
"""
import ast
import io as _io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import dashboard  # noqa: E402
import handoff  # noqa: E402
import lead  # noqa: E402
import lead_io  # noqa: E402
import notify_events  # noqa: E402
import policy  # noqa: E402
import report  # noqa: E402

try:
    import forge_state  # noqa: E402  新模組（#371）
except ImportError:   # 紅燈階段尚未建立：各測試各自失敗
    forge_state = None

USE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use")
LEAD = "lead-bot"
URL = "https://example.invalid/o/r/issues/7#issuecomment-"


def _block(status="ok", phase="report", role="supervisor", issue=7, pr=12):
    return {"phase": phase, "role": role, "issue": issue, "pr": pr, "head_sha": "", "status": status,
            "decisions": [], "blockers": [], "next": "無", "task_hash": ""}


def comment(cid, author=LEAD, block=None, text="說明"):
    body = handoff.render(text, block) if block else text
    return {"author": {"login": author}, "body": body, "url": f"{URL}{cid}", "createdAt": "2026-12-01T00:00:00Z"}


def snap(state="OPEN", labels=(), comments=()):
    """gh issue view --json state,labels,comments 的輸出形狀（假資料）。"""
    return {"state": state, "labels": [{"name": n} for n in labels], "comments": list(comments)}


class FakeGh:
    """假的帳號限定 gh(*args)->str：issue view 回快照、pr view 回 PR 狀態；記下所有 argv。"""

    def __init__(self, issues=None, prs=None):
        self.issues, self.prs, self.calls = issues or {}, prs or {}, []

    def __call__(self, *args):
        self.calls.append(list(args))
        if list(args[:2]) == ["issue", "view"]:
            return json.dumps(self.issues[int(args[2])])
        if list(args[:2]) == ["pr", "view"]:
            return json.dumps({"state": self.prs[int(args[2])]})
        raise AssertionError(f"unexpected gh {args}")


def classify(s, pr_state=None):
    return forge_state.classify(s, 7, {LEAD}, pr_state=pr_state)


class ClassifyTest(unittest.TestCase):
    def test_closed_issue_with_trusted_final_handoff_is_done(self):
        r = classify(snap("CLOSED", comments=[comment(1, block=_block())]))
        self.assertEqual(r["kind"], "done")
        self.assertEqual(r["handoff_url"], f"{URL}1")
        self.assertEqual(r["pr"], 12)

    def test_closed_issue_without_final_handoff_is_not_done(self):
        for comments in ([], [comment(1, block=_block(phase="build", role="builder"))],
                         [comment(1, block=_block(status="blocked"))], [comment(1, text="done #7")]):
            with self.subTest(comments=comments):
                self.assertIsNone(classify(snap("CLOSED", comments=comments))["kind"])

    def test_handoff_from_other_account_is_ignored(self):
        r = classify(snap("CLOSED", comments=[comment(1, author="someone-else", block=_block())]))
        self.assertIsNone(r["kind"])

    def test_handoff_for_other_issue_is_ignored(self):
        self.assertIsNone(classify(snap("CLOSED", comments=[comment(1, block=_block(issue=8))]))["kind"])

    def test_open_issue_with_final_handoff_uses_pr_state(self):
        s = snap("OPEN", comments=[comment(1, block=_block())])
        self.assertEqual(classify(s, pr_state=lambda pr: "MERGED")["kind"], "done")
        self.assertEqual(classify(s, pr_state=lambda pr: "CLOSED")["kind"], "done")
        self.assertIsNone(classify(s, pr_state=lambda pr: "OPEN")["kind"])
        self.assertIsNone(classify(s)["kind"])   # 查不到 PR 狀態：不判定完成

    def test_open_issue_final_handoff_without_pr_is_done(self):
        """放棄且尚無 PR（--abandon）：issue 由 admin 關閉，最終交接留言 pr 為 null 也算完成。"""
        self.assertEqual(classify(snap("OPEN", comments=[comment(1, block=_block(pr=None))]))["kind"], "done")

    def test_escalation_labels_map_to_kind(self):
        for label, kind in (("needs-coordinator", "needs-coordinator"), ("ready-for-human", "ready-for-human"),
                            ("needs-decision", "needs-decision"), ("needs-info", "needs-info"),
                            (report.LEGACY_LABELS[0], "needs-decision")):
            with self.subTest(label=label):
                r = classify(snap(labels=[label, "bug"], comments=[comment(3, block=_block(status="blocked", pr=None))]))
                self.assertEqual(r["kind"], kind)
                self.assertEqual(r["handoff_url"], f"{URL}3")

    def test_no_signal_is_none(self):
        self.assertIsNone(classify(snap(labels=["needs-triage", "bug"]))["kind"])


class ReaderTest(unittest.TestCase):
    def test_github_reader_reads_issue_then_pr_only_when_needed(self):
        gh = FakeGh({7: snap("OPEN", comments=[comment(1, block=_block())]), 8: snap("CLOSED", comments=[
            comment(2, block=_block(issue=8))])}, {12: "MERGED"})
        f = forge_state.GitHubForge("o/r", gh, {LEAD})
        self.assertEqual(f.status(7)["kind"], "done")
        self.assertEqual(f.status(8)["kind"], "done")
        self.assertEqual([c[:2] for c in gh.calls], [["issue", "view"], ["pr", "view"], ["issue", "view"]])
        for c in gh.calls:
            self.assertIn("-R", c)
            self.assertEqual(c[c.index("-R") + 1], "o/r")

    def test_reader_refuses_write_verbs(self):
        f = forge_state.GitHubForge("o/r", FakeGh(), {LEAD})
        for args in (("issue", "edit", "7"), ("issue", "comment", "7"), ("pr", "merge", "1"), ("api", "x"),
                     ("issue", "close", "7"), ("label", "create", "x")):
            with self.subTest(args=args):
                with self.assertRaises(forge_state.ForgeWriteRefused):
                    f._read(*args)

    def test_reader_from_config_dispatches_on_forge_type(self):
        cfg = {"forge": {"type": "github", "repo": "o/r", "accounts": {"lead": LEAD}}}
        f = forge_state.reader(cfg, gh=FakeGh())
        self.assertIsInstance(f, forge_state.GitHubForge)
        with self.assertRaises(NotImplementedError):
            forge_state.reader({"forge": {"type": "gitlab", "repo": "g/p", "accounts": {"lead": LEAD}}}, gh=FakeGh())
        with self.assertRaises(ValueError):
            forge_state.reader({"forge": {"type": "github", "repo": "o/r", "accounts": {}}}, gh=FakeGh())


class FakeHerdr:
    def __init__(self, agents=None, tabs=None):
        self.agents, self.tabs, self.calls = agents or [], tabs or [], []

    def __call__(self, argv):
        argv = list(argv)
        self.calls.append(argv)
        if argv[:2] == ["agent", "list"]:
            return 0, json.dumps({"result": {"agents": self.agents}})
        if argv[:2] == ["tab", "list"]:
            return 0, json.dumps({"result": {"tabs": self.tabs}})
        if argv[:2] == ["agent", "read"]:
            return 0, f"done #7 {URL}9\n"   # lead 畫面上的回報行：不再採信（#371）
        if argv[1:2] == ["close"]:
            closed = argv[2]
            self.agents = [a for a in self.agents if a.get("pane_id") != closed and a.get("tab_id") != closed]
            self.tabs = [t for t in self.tabs if t.get("tab_id") != closed]
        return 0, "{}"


def lead_agent(status="idle"):
    return {"name": "i7-claude-lead", "pane_id": "p1", "tab_id": "t1", "agent_status": status}


def running(n=7):
    t = coordinator.StatusTable()
    t.dispatched(n, 100)
    return t


def forge_of(kind, url=f"{URL}5", pr=12):
    def f(n):
        return {"kind": kind, "handoff_url": url if kind else None, "pr": pr, "pr_state": None}
    return f


class RefreshFromForgeTest(unittest.TestCase):
    def test_forge_done_marks_done_and_ignores_lead_screen(self):
        t = running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 200, forge=forge_of("done")), "reported")
        self.assertEqual(t.rows[7]["state"], "完成")
        self.assertEqual(t.rows[7]["handoff_url"], f"{URL}5")

    def test_lead_screen_report_line_alone_is_not_done(self):
        t = running()
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 200, forge=forge_of(None))
        self.assertNotEqual(t.rows[7]["state"], "完成")

    def test_escalation_labels_from_forge(self):
        for kind, state in (("needs-coordinator", coordinator.NEEDS_COORDINATOR), ("ready-for-human", coordinator.NEEDS_HUMAN),
                            ("needs-decision", "需要決定"), ("needs-info", "需要決定")):
            with self.subTest(kind=kind):
                t = running()
                coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 200, forge=forge_of(kind))
                self.assertEqual(t.rows[7]["state"], state)

    def test_escalated_row_is_reread_and_advances(self):
        """沒有推送：已上報的列每次 refresh 都重讀 forge，決定後的完成或回到進行中都看得到。"""
        t = running()
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 200, forge=forge_of("needs-decision"))
        coordinator.refresh(7, FakeHerdr([lead_agent("working")]), None, t, 300, forge=forge_of(None))
        self.assertEqual(t.rows[7]["state"], "進行中")
        coordinator.refresh(7, FakeHerdr([lead_agent()]), None, t, 400, forge=forge_of("done"))
        self.assertEqual(t.rows[7]["state"], "完成")

    def test_forge_error_changes_nothing(self):
        def boom(n):
            raise lead_io.GhError("rate limited")
        t = running()
        self.assertEqual(coordinator.refresh(7, FakeHerdr([]), None, t, 200, forge=boom), "unknown")
        self.assertEqual(t.rows[7]["state"], "進行中")


class StatusCliTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "state.json")
        t = running()
        t.save(self.state)

    def status(self, forge, h):
        buf = _io.StringIO()
        with redirect_stdout(buf), redirect_stderr(_io.StringIO()):
            rc = coordinator.main(["status", "--state", self.state, "--refresh"], run=h, now=500, forge=forge)
        return rc, buf.getvalue()

    def test_refresh_closes_group_only_on_forge_done(self):
        h = FakeHerdr([lead_agent()], [{"tab_id": "t1", "label": "i7"}])
        rc, out = self.status(forge_of(None), h)
        self.assertEqual(rc, 0)
        self.assertNotIn(["tab", "close", "t1"], h.calls)
        rc, out = self.status(forge_of("done"), h)
        self.assertIn(["tab", "close", "t1"], h.calls)
        self.assertIn("關閉 #7", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "完成")

    def test_report_line_subcommand_no_longer_closes(self):
        h = FakeHerdr([lead_agent()], [{"tab_id": "t1", "label": "i7"}])
        buf = _io.StringIO()
        with redirect_stdout(buf), redirect_stderr(_io.StringIO()):
            rc = coordinator.main(["report", "--state", self.state, "--line", f"done #7 {URL}9"], run=h, now=500)
        self.assertNotEqual(rc, 0)
        self.assertNotIn(["tab", "close", "t1"], h.calls)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")


class DispatchCommandTest(unittest.TestCase):
    def test_lead_run_command_has_no_coordinator_or_report_channel(self):
        cmd = coordinator.lead_run_command("/c.toml", 7, "x", "/ws", "/ws/src")
        self.assertNotIn("--coordinator", cmd)
        self.assertNotIn("--report-file", cmd)
        import inspect
        params = inspect.signature(coordinator.lead_run_command).parameters
        self.assertNotIn("coordinator", params)
        self.assertNotIn("report_file", params)

    def test_dispatch_records_config_for_forge_reads(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 100, config="/c.toml")
        self.assertEqual(t.rows[7]["config"], "/c.toml")


class LeadNoReturnTest(unittest.TestCase):
    """lead 完成或上報時不產生任何對 coordinator 的訊息或事件。"""

    class IO:
        def __init__(self):
            self.log = []

        def issue_url(self, issue):
            return f"{URL}0"

        def comment(self, issue, body):
            self.log.append("comment")
            return f"{URL}1"

        def add_label(self, issue, label):
            self.log.append(("label", label))

        def cleanup(self, issue):
            self.log.append("cleanup")

        def notify(self, line):   # 繞過：io 仍提供 notify 時也不得被呼叫
            self.log.append(("notify", line))

    def test_done_and_escalation_write_forge_only(self):
        with tempfile.TemporaryDirectory() as box:
            io = self.IO()
            res = lead.close_team(7, io, "merged", 12, "abc1234", False)
            self.assertEqual(res["status"], "done")
            self.assertNotIn("incomplete", res)
            io2 = self.IO()
            res2 = lead._escalate(7, io2, {"kind": "coordinator_decision", "question": "停在上限"})
            self.assertNotIn("incomplete", res2)
            for log in (io.log, io2.log):
                self.assertFalse([x for x in log if isinstance(x, tuple) and x[0] == "notify"], log)
            self.assertIn(("label", "needs-coordinator"), io2.log)
            self.assertFalse(os.path.exists(notify_events.path(box)))

    def test_lead_io_has_no_notify(self):
        self.assertFalse(hasattr(lead_io.LeadIO, "notify"))

    def test_lead_source_cannot_write_events(self):
        with tempfile.TemporaryDirectory() as box:
            with self.assertRaises(ValueError):
                notify_events.append(box, "lead", f"done #7 {URL}1")
            self.assertFalse(os.path.exists(notify_events.path(box)))

    def test_lead_prompts_forbid_messaging_the_coordinator(self):
        for text in (lead.prompt(7, "/c.toml"), lead.prompt(7, "/c.toml", cmd="python3 -I x")):
            with self.subTest(text=text[:20]):
                self.assertIn("不得以 herdr 或任何方式傳訊給 coordinator", text)
                self.assertNotIn("回報一行狀態", text)


LEAD_FILES = ("lead.py", "lead_io.py", "lead_run.py")


def lead_returns(src, fname="<src>"):
    """lead 端對 coordinator 的回傳：呼叫 .notify(...)、匯入或使用 notify_events、組 watch-notify 或 --coordinator 參數傳遞。"""
    hits = []
    for n in ast.walk(ast.parse(src)):
        if isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute) and n.func.attr == "notify":
            hits.append((fname, n.lineno, "notify()"))
        elif isinstance(n, (ast.Import, ast.ImportFrom)):
            names = [a.name for a in n.names] + ([n.module] if isinstance(n, ast.ImportFrom) and n.module else [])
            if "notify_events" in names:
                hits.append((fname, n.lineno, "import notify_events"))
        elif isinstance(n, ast.Name) and n.id == "notify_events":
            hits.append((fname, n.lineno, "notify_events"))
        elif isinstance(n, ast.Attribute) and n.attr == "coordinator" and isinstance(n.ctx, ast.Load):
            hits.append((fname, n.lineno, ".coordinator"))
        elif isinstance(n, ast.Constant) and isinstance(n.value, str) and ("notify.jsonl" in n.value or "watch-notify" in n.value):
            hits.append((fname, n.lineno, "notify channel"))
    return hits


class LeadSourceScanTest(unittest.TestCase):
    def test_lead_files_have_no_coordinator_return(self):
        hits = []
        for f in LEAD_FILES:
            with open(os.path.join(USE, f), encoding="utf-8") as fh:
                hits += lead_returns(fh.read(), f)
        self.assertEqual(hits, [])

    def test_bypass_snippets_are_caught(self):
        for src in ("io.notify(line)\n", "import notify_events\n", "from x import notify_events\n",
                    "def f(box):\n    return notify_events.append(box, 'lead', 'x')\n",
                    "if a.coordinator:\n    pass\n", "p = 'notify.jsonl'\n", "cmd = ['coordinator.py', 'watch-notify']\n"):
            with self.subTest(src=src):
                self.assertTrue(lead_returns(src), src)


class PolicyTest(unittest.TestCase):
    CTX = {"worktree": "/w/demo_ws/worktree/7/x", "box": "/w/demo_ws/.box", "ws": "/w/demo_ws", "issue": "7",
           "herdr_ids": ["w4:tH", "w4:pA"]}

    def d(self, cmd, role="lead"):
        return policy.decide_command(policy.load(), role, cmd, self.CTX, self.CTX["worktree"])

    def test_prompt_to_coordinator_denied_even_with_own_token(self):
        for cmd in ("herdr agent prompt coordinator 'lead done #7'", "herdr agent prompt main i7",
                    "herdr agent prompt main i7-claude-lead done", "herdr agent prompt --wait main i7",
                    "herdr pane run w4:pA 'herdr agent prompt coordinator x'", "herdr pane run w4:pA herdr"):
            for role in ("lead", "builder", "reviewer"):
                with self.subTest(cmd=cmd, role=role):
                    v, why = self.d(cmd, role)
                    self.assertEqual(v, "deny")
                    self.assertIn("#371", why)

    def test_prompt_to_own_issue_agents_still_allowed(self):
        for cmd in ("herdr agent prompt i7-codex-builder 'next'", "herdr agent prompt w4:pA hi"):
            with self.subTest(cmd=cmd):
                self.assertEqual(self.d(cmd)[0], "allow")

    def test_coordinator_role_unaffected(self):
        self.assertEqual(self.d("herdr agent prompt i31-claude-lead x", "coordinator")[0], "allow")


class DashboardForgeTest(unittest.TestCase):
    def test_tick_reads_forge_and_writes_no_events(self):
        with tempfile.TemporaryDirectory() as d:
            state = os.path.join(d, "state.json")
            box = os.path.join(d, "box")
            t = running()
            t.save(state)
            h = FakeHerdr([])
            dashboard.tick(state, h, 200, box=box, desktop=False, providers={}, forge=forge_of(None))   # 建立基準
            text, events = dashboard.tick(state, h, 300, box=box, desktop=False, providers={}, forge=forge_of("done"))
            self.assertIn("完成", text)
            self.assertIn("PR #12", text)
            self.assertFalse(os.path.exists(notify_events.path(box)))
            self.assertEqual(coordinator.StatusTable.load(state).rows[7]["state"], "進行中")   # 看板不寫回狀態表


class WriterReaderContractTest(unittest.TestCase):
    """lead 實際貼出的留言（close_team、_escalate）要被 classify 讀成相同的結論；同一個「最終交接留言」定義。"""

    class IO(LeadNoReturnTest.IO):
        def __init__(self):
            super().__init__()
            self.bodies = []

        def comment(self, issue, body):
            self.bodies.append(body)
            return super().comment(issue, body)

    def posted(self, fn):
        io = self.IO()
        fn(io)
        return [comment(i + 1, text=b) for i, b in enumerate(io.bodies)], io

    def test_merged_final_handoff_is_done(self):
        cs, _ = self.posted(lambda io: lead.close_team(7, io, "merged", 12, "abc1234def56", False))
        self.assertEqual(classify(snap("CLOSED", comments=cs))["kind"], "done")
        self.assertIsNone(classify(snap("OPEN", comments=cs), pr_state=lambda pr: "OPEN")["kind"])

    def test_abandoned_without_pr_is_done_on_open_issue(self):
        cs, _ = self.posted(lambda io: lead.close_team(7, io, "abandoned", None, "", False, reason="需求取消"))
        self.assertEqual(classify(snap("OPEN", comments=cs))["kind"], "done")

    def test_escalation_comment_is_not_done(self):
        cs, io = self.posted(lambda io: lead._escalate(7, io, {"kind": "coordinator_decision", "question": "停在上限"}))
        labels = [x[1] for x in io.log if isinstance(x, tuple) and x[0] == "label"]
        r = classify(snap("CLOSED", labels=labels, comments=cs))
        self.assertEqual(r["kind"], "needs-coordinator")
        self.assertEqual(r["handoff_url"], f"{URL}1")

    def test_single_final_handoff_definition(self):
        self.assertTrue(handoff.is_final(_block()))
        self.assertFalse(handoff.is_final(_block(status="blocked")))
        self.assertFalse(handoff.is_final(_block(phase="build", role="builder")))


class MissingConfigWarningTest(unittest.TestCase):
    """舊狀態檔的列沒有記設定檔：不讀 forge 時要明說，不能靜默把完成的 lead 當成疑似異常。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "state.json")
        t = running()
        t.save(self.state)

    def test_status_refresh_warns_about_rows_without_config(self):
        err = _io.StringIO()
        with redirect_stdout(_io.StringIO()), redirect_stderr(err):
            coordinator.main(["status", "--state", self.state, "--refresh"], run=FakeHerdr([lead_agent()]), now=500)
        self.assertIn("#7", err.getvalue())
        self.assertIn("--config", err.getvalue())

    def test_dashboard_warns_about_rows_without_config(self):
        err = _io.StringIO()
        with redirect_stdout(_io.StringIO()), redirect_stderr(err):
            coordinator.main(["dashboard", "--state", self.state, "--box", self.tmp, "--once", "--no-desktop"],
                             run=FakeHerdr([lead_agent()]), now=500)
        self.assertIn("#7", err.getvalue())
        self.assertIn("--config", err.getvalue())




class DeadChannelRemovedTest(unittest.TestCase):
    """沒有寫入者也沒有讀者的通道整個移除（#371）：notify_events、watch-notify、lead-<n>.report。"""

    def test_notify_events_module_is_gone(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec("notify_events"))

    def test_watch_notify_subcommand_is_gone(self):
        with redirect_stderr(_io.StringIO()), self.assertRaises(SystemExit):
            coordinator.main(["watch-notify", "--ws", tempfile.mkdtemp(), "--iterations", "1"])

    def test_lead_run_writes_no_report_file(self):
        import inspect
        import lead_run
        self.assertFalse(hasattr(lead_run, "write_report"))
        self.assertFalse(hasattr(lead_run, "report_path"))
        self.assertEqual(list(inspect.signature(lead_run.emit_result).parameters), ["res"])
        with tempfile.TemporaryDirectory() as d:
            cwd = os.getcwd()
            os.chdir(d)
            try:
                with redirect_stdout(_io.StringIO()):
                    lead_run.emit_result({"status": "done", "report": f"done #7 {URL}1"})
            finally:
                os.chdir(cwd)
            self.assertEqual(os.listdir(d), [])


if __name__ == "__main__":
    unittest.main()
