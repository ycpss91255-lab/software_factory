"""issue lead（#143）：以假 herdr 與假 io 測試通過、退回、上報三種路徑。不連 GitHub。"""
import os
import sys
import tempfile
import unittest
from unittest import mock

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import handoff  # noqa: E402
import lead  # noqa: E402
import report  # noqa: E402

URL = "https://example.invalid/org/repo/issues/7"
CMT = URL + "#issuecomment-9"


class FakeHerdr:
    def __init__(self):
        self.calls = []

    def __call__(self, *args):
        self.calls.append(args)
        if args[:2] == ("tab", "list"):
            return {"result": {"tabs": []}}
        if args[:2] == ("tab", "create"):
            return {"result": {"tab": {"tab_id": "t1"}, "root_pane": {"pane_id": "p1"}}}
        return {}


class FakeIO:
    def __init__(self, results):
        self.results = list(results)
        self.log = []
        self.comments = []

    def issue_url(self, issue):
        return f"https://example.invalid/org/repo/issues/{issue}"

    def verify(self, issue):
        self.log.append("verify")
        return self.results.pop(0)

    def fix(self, issue, feedback):
        self.log.append(("fix", feedback))

    def record_decision(self, issue, decision):
        self.log.append(("decision", decision["kind"]))

    def merge(self, issue):
        self.log.append("merge")
        return {"pr": 12, "head_sha": "abc1234"}

    def cleanup(self, issue):
        self.log.append("cleanup")

    def comment(self, issue, body):
        self.comments.append(body)
        self.log.append("comment")
        return CMT

    def add_label(self, issue, label):
        self.log.append(("label", label))

    def notify(self, line):
        self.log.append(("notify", line))


OK = {"gates_ok": True, "review": "pass"}
BAD = {"gates_ok": False, "review": "return", "feedback": "缺紅燈證據"}


class NamingTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(lead.lead_name(7), "i7-claude-lead")
        self.assertEqual(lead.tab_label(7), "i7")


class LaunchTest(unittest.TestCase):
    def test_launch_uses_herdr_in_issue_tab(self):
        h = FakeHerdr()
        with tempfile.TemporaryDirectory() as box:
            lead.launch(7, "cfg.toml", "ws1", "/work/ws/src", "lead-acct", coordinator="coord-main", herdr=h, model="m", effort="high",
                        sleep=lambda s: None, box=box)
        c = h.calls
        create = next(x for x in c if x[:2] == ("tab", "create"))   # 由 team_layout 建立（#271）
        self.assertIn("i7", create)
        run = next(x for x in c if x[:2] == ("pane", "run"))
        self.assertIn("GH_TOKEN", run[-1])
        self.assertIn("lead-acct", run[-1])
        start = next(x for x in c if x[:2] == ("agent", "start"))
        self.assertEqual(start[2], "i7-claude-lead")
        self.assertIn("--kind", start)
        self.assertIn("claude", start)
        self.assertIn("--model", start)
        prompt = next(x for x in c if x[:2] == ("agent", "prompt"))
        self.assertEqual(prompt[2], "i7-claude-lead")
        self.assertIn("#7", prompt[3])
        self.assertIn("cfg.toml", prompt[3])

    def test_prompt_has_no_token_or_pii(self):
        p = lead.prompt(7, "cfg.toml")
        self.assertEqual(report._scan({"p": p}), [])
        for label in report.ESCALATION_LABELS:
            self.assertIn(label, p)

    def test_prompt_has_no_home_path_wherever_checkout_lives(self):
        # checkout 放在家目錄下（實際工作區皆然）時，prompt 不得帶出模組的絕對路徑（#380）
        home_like = os.path.join("/home", "someone", "ws", "herdr-tracks", "use")
        with mock.patch.object(lead, "HERE", home_like):
            for p in (lead.prompt(7, "cfg.toml"), lead.prompt(7, "cfg.toml", cmd="python3 -I lead_run.py")):
                self.assertEqual(report._scan({"p": p}), [])
                self.assertNotIn("/home/", p)
                self.assertIn("herdr-tracks/use/session_message.py", p)


class JudgeTest(unittest.TestCase):
    def test_pass(self):
        self.assertEqual(lead.judge(OK, 0)["action"], "merge")

    def test_gate_fail_returns(self):
        a = lead.judge(BAD, 0)
        self.assertEqual(a["action"], "return")
        self.assertEqual(a["feedback"], "缺紅燈證據")

    def test_review_return_even_if_gates_ok(self):
        self.assertEqual(lead.judge({"gates_ok": True, "review": "return", "feedback": "x"}, 0)["action"], "return")

    def test_failures_over_limit_escalate_to_the_coordinator(self):
        a = lead.judge(BAD, 3, max_failures=3)
        self.assertEqual(a["action"], "escalate")
        self.assertEqual(a["escalation"]["kind"], "coordinator_decision")

    def test_scope_change_escalates(self):
        d = {"kind": "scope_change", "question": "要放寬範圍嗎？",
             "options": [{"name": "A", "impact": "多改"}], "recommendation": "A"}
        a = lead.judge({**OK, "decision": d}, 0)
        self.assertEqual(a["action"], "escalate")
        self.assertEqual(a["escalation"]["kind"], "needs_decision")

    def test_lead_may_decide_return(self):
        a = lead.judge({**OK, "decision": {"kind": "return", "summary": "退回"}}, 0)
        self.assertEqual(a["action"], "merge")
        self.assertEqual(a["decisions"][0]["kind"], "return")

    def test_conflict_escalates(self):
        a = lead.judge({**OK, "conflict": 9}, 0)
        self.assertEqual(a["escalation"]["kind"], "cross_issue_conflict")
        self.assertEqual(a["escalation"]["other_issue"], 9)

    def test_blocker_escalates(self):
        a = lead.judge({"blocker": "權限不足"}, 0)
        self.assertEqual(a["escalation"]["kind"], "unrecoverable")


class MergeFailureTest(unittest.TestCase):
    def test_merge_error_escalates_as_unrecoverable(self):
        import lead_io

        class IO(FakeIO):
            def merge(self, issue):
                raise lead_io.MergeError("PR #12 等待合併逾時")
        io = IO([OK])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "blocked")
        self.assertIn(("label", "ready-for-human"), io.log)
        self.assertNotIn("cleanup", io.log)
        self.assertIn("逾時", io.comments[-1])


class RunTest(unittest.TestCase):
    def test_pass_path(self):
        io = FakeIO([OK])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertEqual(io.log, ["verify", "merge", "cleanup", "comment"])   # 不呼叫 notify（#371）
        self.assertEqual(handoff.check_comment(io.comments[0]), [])
        self.assertEqual(report.parse_report(r["report"])["handoff_url"], CMT)
        self.assertEqual([x for x in io.log if isinstance(x, tuple) and x[0] == "label"], [])

    def test_return_then_pass(self):
        io = FakeIO([BAD, OK])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "done")
        self.assertIn(("fix", "缺紅燈證據"), io.log)
        self.assertEqual(io.log.count("verify"), 2)

    def test_gate_fail_over_limit_escalates_no_endless_retry(self):
        io = FakeIO([BAD] * 10)
        r = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(r["status"], "blocked")
        self.assertEqual(io.log.count("verify"), 3)
        self.assertEqual([x for x in io.log if isinstance(x, tuple) and x[0] == "fix"].__len__(), 2)
        self.assertIn(("label", "needs-coordinator"), io.log)
        self.assertNotIn("merge", io.log)

    def test_escalate_needs_decision(self):
        d = {"kind": "seam_change", "question": "改 seam？",
             "options": [{"name": "A", "impact": "x"}], "recommendation": "A"}
        io = FakeIO([{**OK, "decision": d}])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "needs-decision")
        self.assertEqual(io.log[-1], ("label", "needs-info"))   # 不呼叫 notify（#371）
        self.assertEqual(handoff.check_comment(io.comments[0]), [])
        self.assertNotIn("merge", io.log)
        self.assertNotIn("cleanup", io.log)

    def test_lead_decision_is_recorded_before_merge(self):
        io = FakeIO([{**OK, "decision": {"kind": "approve", "summary": "單次批准"}}])
        lead.run_issue(7, io)
        self.assertLess(io.log.index(("decision", "approve")), io.log.index("merge"))

    def test_only_three_escalation_kinds(self):
        self.assertEqual(set(lead.ESCALATION_KINDS), set(report.KINDS))

    def test_every_run_ends_with_comment_and_never_notifies(self):
        for res in ([OK], [{"blocker": "x"}], [{**OK, "conflict": 9}]):
            io = FakeIO(res)
            r = lead.run_issue(7, io)
            self.assertFalse([x for x in io.log if isinstance(x, tuple) and x[0] == "notify"])   # lead 不回傳 coordinator（#371）
            self.assertNotIn("notify", r.get("incomplete", []))
            self.assertIn("comment", io.log)


class SeamsAutoTest(unittest.TestCase):
    BODY = "## 目標\nx\n\n## Test seams\n- cli｜抓得到：參數錯誤｜抓不到：網路\n"

    class IO:
        def __init__(self, body):
            self.body = body

        def issue_body(self, issue):
            return self.body

    def test_load_seams_reads_issue_body_through_io(self):
        seams, errs = lead.load_seams(7, self.IO(self.BODY))
        self.assertEqual(errs, [])
        self.assertEqual(seams[0]["interface"], "cli")

    def test_load_seams_reports_missing_field(self):
        seams, errs = lead.load_seams(7, self.IO("## 目標\nx\n"))
        self.assertEqual(seams, [])
        self.assertTrue(errs)


if __name__ == "__main__":
    unittest.main()
