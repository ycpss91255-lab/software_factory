"""needs-coordinator（#367）：lead_run 內建停止點改標 needs-coordinator，ready-for-human 只留給真正需要人的事。

抓得到：內建停止點（達上限、head 未變、驅動失敗、重啟失敗）仍標 ready-for-human、重大清單誤標 needs-coordinator、
needs-coordinator 的通知寫成需要人處理、lead_run 新增停止點卻沒有指定原因。抓不到：coordinator 的判斷品質、通知送達。
全部用假 io 與假 herdr，不連 GitHub。
"""
import ast
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import coordinator  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import report  # noqa: E402
import test_dashboard  # noqa: E402
import uncovered  # noqa: E402
from test_lead import BAD, FakeIO as LeadFakeIO  # noqa: E402
from test_lead_io import FakeRun, REPO, mk  # noqa: E402
from test_lead_run import FakeDrive, GOOD_BUILD, make, ok  # noqa: E402
from test_report import URL, esc  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402
from test_stale_verdict import returned_once  # noqa: E402

LEAD_RUN = os.path.join(HERE, "..", "use", "lead_run.py")
COORD = "needs-coordinator"
HUMAN = "ready-for-human"


def labels(io):
    return [x[1] for x in io.log if isinstance(x, tuple) and x[0] == "label"]


def escalated_label(res, fails=0):
    act = lead.judge(res, fails)
    assert act["action"] == "escalate", act
    return report.label_for(act["escalation"])


class ReasonLabelTest(unittest.TestCase):
    """原因 → 標籤對照（純函式）。"""

    def test_coordinator_decision_maps_to_needs_coordinator(self):
        self.assertEqual(report.REASON_LABELS["coordinator_decision"], COORD)
        self.assertEqual(report.label_for(esc(kind="coordinator_decision")), COORD)
        self.assertIn("coordinator_decision", report.KINDS)
        self.assertIn(COORD, report.ESCALATION_LABELS)
        self.assertIn(COORD, report.STATUS_LABELS)

    def test_unrecoverable_stays_ready_for_human(self):
        self.assertEqual(report.label_for(esc(kind="unrecoverable")), HUMAN)

    def test_every_major_rule_is_ready_for_human(self):
        for rule in uncovered.MAJOR_IDS:
            self.assertEqual(report.label_for(esc(kind="unrecoverable", rule=rule)), HUMAN, rule)

    def test_bypass_a_major_rule_relabelled_needs_coordinator_is_rejected(self):
        for rule in uncovered.MAJOR_IDS:
            e = esc(kind="coordinator_decision", rule=rule)
            with self.assertRaises(ValueError, msg=rule):
                report.label_for(e)
            self.assertTrue(report.validate_escalation(e), rule)

    def test_a_major_rule_escalation_through_lead_still_lands_on_ready_for_human(self):
        io = LeadFakeIO([])
        lead._escalate(7, io, {"kind": "coordinator_decision", "rule": "push", "question": "推送到 main"})
        self.assertEqual(labels(io), [HUMAN])


class NotifyTextTest(unittest.TestCase):
    """通知文字組裝：needs-coordinator 不寫成需要人處理。"""

    def test_lead_notify_line_carries_the_label(self):
        self.assertEqual(report.format_notify(esc(kind="coordinator_decision")), f"{COORD} #7 {URL}")

    def test_relay_says_coordinator_decides_by_contract_not_a_human(self):
        text = coordinator.relay_to_user(f"{COORD} #7 {URL}")
        self.assertIn("需要 coordinator 依 contract 決定", text)
        self.assertNotIn("需要你", text)
        self.assertNotIn("人處理", text)
        self.assertIn(URL, text)

    def test_ready_for_human_relay_is_unchanged(self):
        lookup = {"keywords": ["權限"], "sources": {"references": 3, "issues": 5}, "hits": []}   # #377：須附 lookup 結果
        self.assertIn("需要你處理", coordinator.relay_to_user(f"{HUMAN} #7 {URL}", question="需要 repo 權限", lookup=lookup))

    def test_handoff_next_step_does_not_ask_a_human(self):
        io = LeadFakeIO([])
        lead._escalate(7, io, {"kind": "coordinator_decision", "question": "閘門連續失敗"})
        self.assertIn("coordinator", io.comments[-1])
        self.assertNotIn("需要人處理", io.comments[-1])


class LeadStopPointTest(unittest.TestCase):
    """lead 的停止點：達上限標 needs-coordinator；builder 自己回報的阻礙（可能是登入、權限）仍是 ready-for-human。"""

    def test_failures_over_the_limit_are_needs_coordinator(self):
        a = lead.judge(BAD, 3, max_failures=3)
        self.assertEqual(a["escalation"]["kind"], "coordinator_decision")
        io = LeadFakeIO([BAD])
        lead.run_issue(7, io, max_failures=0)
        self.assertEqual(labels(io), [COORD])

    def test_an_unexpected_exception_is_needs_coordinator(self):
        """未預期的例外是工具缺陷，由 coordinator 分流，不交給人（#367）。"""
        class Boom(LeadFakeIO):
            def verify(self, issue):
                raise RuntimeError("boom")
        io = Boom([])
        res = lead.run_issue_safe(7, io, err=__import__("io").StringIO())
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(labels(io), [COORD])
        self.assertTrue(res["report"].startswith(COORD))

    def test_a_blocker_carries_its_reason_into_the_escalation(self):
        self.assertEqual(escalated_label({"blocker": "x", "reason": "coordinator_decision"}), COORD)
        self.assertEqual(escalated_label({"blocker": "x", "reason": "unrecoverable"}), HUMAN)


class RunnerStopPointTest(unittest.TestCase):
    """lead_run 的內建停止點：驅動失敗、重啟失敗、head 未變。"""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.mkdtemp()

    def test_drive_failure_is_needs_coordinator(self):
        d = FakeDrive()
        d.on("builder", (4, {"status": "failed", "error": "agent 已不存在"}))
        r, _, _ = make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertEqual(res["reason"], "coordinator_decision")
        self.assertEqual(escalated_label(res), COORD)

    def test_drive_failure_during_fix_is_needs_coordinator(self):
        s = Setup()
        s.r.verify(7)
        s.drive.on("builder", (4, {"status": "failed", "error": "agent 已不存在"}))
        s.r.fix(7, "x")
        res = s.r.verify(7)
        self.assertIn("驅動 builder 失敗", res["blocker"])
        self.assertEqual(escalated_label(res), COORD)

    def test_restart_failure_is_needs_coordinator(self):
        s = Setup()
        s.r.verify(7)
        s.r.fix(7, "x")
        s.fh.fail.add("pane close")
        res = s.r.verify(7)
        self.assertIn("舊 agent 關不掉", res["blocker"])
        self.assertEqual(escalated_label(res, s.r.fix_rounds()), COORD)

    def test_head_unchanged_after_fix_is_needs_coordinator(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD))   # builder 回報修正完成，但 head 不變
        res = p.process()
        self.assertEqual(res["status"], "blocked")
        self.assertIn(("label", COORD), p.io.log)
        self.assertNotIn(("label", HUMAN), p.io.log)

    def test_builder_reported_blocker_stays_ready_for_human(self):
        d = FakeDrive()
        d.on("builder", ok(dict(GOOD_BUILD, status="blocked_real", blockers=["缺權限"])))
        r, _, _ = make(self.tmp, drive=d)
        res = r.verify(7)
        self.assertEqual(escalated_label(res), HUMAN)


def reasonless_stops(source):
    """lead_run 的停止點必須指定原因：回傳違規行號。
    規則：含 "blocker" 鍵的 dict 字面值必須同時有 "reason" 鍵（值為 None 的初始值除外）；
    ctx["blocker"] 只能在 Runner._hold 內指定。"""
    bad = []
    tree = ast.parse(source)
    holders = {id(n) for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name == "_hold" for n in ast.walk(f)}
    for node in ast.walk(tree):
        if isinstance(node, ast.Dict):
            keys = {k.value: v for k, v in zip(node.keys, node.values) if isinstance(k, ast.Constant)}
            if "blocker" in keys and "reason" not in keys:
                v = keys["blocker"]
                if not (isinstance(v, ast.Constant) and v.value is None):
                    bad.append(node.lineno)
        targets = node.targets if isinstance(node, ast.Assign) else [node.target] if isinstance(node, (ast.AugAssign, ast.AnnAssign)) else []
        flat = []
        while targets:   # 拆開 a, b = … 的多重指定
            t = targets.pop()
            targets += t.elts if isinstance(t, (ast.Tuple, ast.List)) else []
            flat.append(t)
        for t in flat:
            if (isinstance(t, ast.Subscript) and isinstance(t.slice, ast.Constant) and t.slice.value == "blocker"
                    and id(t) not in holders):
                bad.append(t.lineno)
    return bad


class StopPointsNeedAReasonTest(unittest.TestCase):
    """強制方式：lead_run 每個停止點都要指定原因（程式掃描）。"""

    def test_every_stop_point_in_lead_run_names_its_reason(self):
        with open(LEAD_RUN, encoding="utf-8") as f:
            self.assertEqual(reasonless_stops(f.read()), [])

    def test_bypass_a_new_stop_point_without_a_reason_is_caught(self):
        self.assertEqual(reasonless_stops('def verify(self):\n    return {"blocker": "新的停止點"}\n'), [2])
        self.assertEqual(reasonless_stops('def fix(self):\n    self.ctx["blocker"] = "x"\n'), [2])
        self.assertEqual(reasonless_stops('def fix(self):\n    self.ctx["blocker"], y = "x", 1\n'), [2])

    def test_the_holder_rejects_an_unknown_reason(self):
        r, _, _ = make(__import__("tempfile").mkdtemp(), drive=FakeDrive())
        with self.assertRaises(ValueError):
            r._hold("x", "needs_decision")
        with self.assertRaises(ValueError):
            r._stop("x", "")

    def test_judge_rejects_a_blocker_reason_outside_the_stop_reasons(self):
        with self.assertRaises(ValueError):
            lead.judge({"blocker": "x", "reason": "needs_decision"}, 0)


class StatusLabelExclusivityTest(unittest.TestCase):
    """needs-coordinator 是狀態標籤：與 ready-for-human 互斥，缺標籤時沿用既有的先建立再重試。"""

    def test_needs_coordinator_replaces_ready_for_human_in_one_edit(self):
        r = FakeRun()
        r.on("gh", "issue", "view", out=json.dumps([HUMAN]))
        io, _ = mk(r)
        io.add_label(7, COORD)
        edits = [c for c in r.cmds() if c[:3] == ["gh", "issue", "edit"]]
        self.assertEqual(edits, [["gh", "issue", "edit", "7", "-R", REPO, "--add-label", COORD, "--remove-label", HUMAN]])

    def test_missing_label_is_created_then_retried(self):
        r = FakeRun()
        r.on("gh", "issue", "view", out=json.dumps([]))
        r.on("gh", "issue", "edit", seq=[(1, f"label '{COORD}' not found"), (0, "")])
        io, _ = mk(r)
        io.add_label(7, COORD)
        creates = [c for c in r.cmds() if c[:3] == ["gh", "label", "create"]]
        self.assertEqual(len(creates), 1)
        self.assertIn(COORD, creates[0])


class CoordinatorStateTest(unittest.TestCase):
    """coordinator 狀態表（dashboard 照原樣顯示）分開顯示 needs-coordinator 與 ready-for-human，兩者都整組保留。"""

    def test_the_two_labels_get_distinct_kept_states(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.dispatched(8, 1)
        t.on_forge(7, {"kind": COORD, "handoff_url": URL}, 2)   # forge 的上報標籤（#371）
        t.on_forge(8, {"kind": HUMAN, "handoff_url": URL}, 2)
        s7, s8 = t.rows[7]["state"], t.rows[8]["state"]
        self.assertNotEqual(s7, s8)
        self.assertIn("coordinator", s7)
        for s in (s7, s8):
            self.assertIn(s, coordinator.KEEP_STATES)
            self.assertIn(s, coordinator.NOTIFY_STATES)

    def test_herdr_status_does_not_overwrite_the_escalation_state(self):
        t = coordinator.StatusTable()
        t.on_forge(7, {"kind": COORD, "handoff_url": URL}, 2)
        state = t.rows[7]["state"]
        t.on_agent_status(7, "idle", 3)
        self.assertEqual(t.rows[7]["state"], state)

    def test_relay_text_for_the_coordinator_state(self):
        self.assertIn("需要 coordinator 依 contract 決定", coordinator.relay_to_user(f"{COORD} #7 {URL}"))

    def test_status_refresh_records_the_coordinator_state_from_forge(self):
        import io as _io
        import tempfile
        from contextlib import redirect_stdout
        state = os.path.join(tempfile.mkdtemp(), "s.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(state)
        buf = _io.StringIO()
        with redirect_stdout(buf):
            rc = coordinator.main(["status", "--state", state, "--refresh"], run=test_dashboard.FakeHerdr(), now=50,
                                  forge=lambda n: {"kind": COORD, "handoff_url": URL})
        self.assertEqual(rc, 0)
        self.assertIn("coordinator", coordinator.StatusTable.load(state).rows[7]["state"])


class DashboardShowsBothTest(test_dashboard.Base):
    """forge 上是上報標籤時（#371），看板（coordinator.refresh）也分開顯示兩種狀態，不被 herdr 狀態蓋成進行中。"""

    def board(self, line):
        h = test_dashboard.FakeHerdr()
        self.tick(h, 1100)
        self.report(line)
        text, _ = self.tick(h, 1200)
        return text

    def test_needs_coordinator_line_in_the_report_file_is_shown(self):
        self.assertIn(coordinator.NEEDS_COORDINATOR, self.board(f"{COORD} #7 {test_dashboard.URL}"))

    def test_ready_for_human_line_in_the_report_file_is_shown(self):
        text = self.board(f"{HUMAN} #7 {test_dashboard.URL}")
        self.assertIn(coordinator.NEEDS_HUMAN, text)
        self.assertNotIn(coordinator.NEEDS_COORDINATOR, text)

    def test_refresh_reads_the_escalation_label_from_forge(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        fg = lambda n: {"kind": COORD, "handoff_url": URL}   # noqa: E731
        self.assertEqual(coordinator.refresh(7, test_dashboard.FakeHerdr(), None, t, 2, forge=fg), "reported")
        self.assertEqual(t.rows[7]["state"], coordinator.NEEDS_COORDINATOR)


if __name__ == "__main__":
    unittest.main()
