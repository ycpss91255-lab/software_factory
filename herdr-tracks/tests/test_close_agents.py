"""完成即關閉相關 agent 與 tab（#188、#233）：forge 判定 done 後關閉 lead 與 tab（#371）、驗證無殘留、孤兒掃描；階段結束不關閉（#233）。全部以假 herdr 測試。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import cleanup  # noqa: E402
import coordinator  # noqa: E402

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import test_lead_run as tlr  # noqa: E402

URL = "https://example.invalid/o/r/issues/7#issuecomment-9"


class StatefulHerdr:
    """會真的移除資源的假 herdr：pane close 移除 agent，tab close 連同其中的 agent 一併移除。
    stubborn 內的 pane 或 tab 前 N 次關不掉（模擬殘留）。"""

    def __init__(self, agents=(), tabs=(), stubborn=None, never=()):
        self.agents, self.tabs = [dict(a) for a in agents], [dict(t) for t in tabs]
        self.stubborn = dict(stubborn or {})   # id → 還要失敗幾次
        self.never = set(never)                 # 永遠關不掉
        self.calls = []

    def __call__(self, argv):
        argv = [a for a in argv if a != "--machine"]
        self.calls.append(argv)
        if argv[:2] == ["agent", "list"]:
            return 0, json.dumps({"result": {"agents": self.agents}})
        if argv[:2] == ["tab", "list"]:
            return 0, json.dumps({"result": {"tabs": self.tabs}})
        if argv[:2] == ["pane", "close"]:
            pid = argv[2]
            if self._refuse(pid):
                return 0, ""
            self.agents = [a for a in self.agents if a["pane_id"] != pid]
            return 0, ""
        if argv[:2] == ["tab", "close"]:
            tid = argv[2]
            if self._refuse(tid):
                return 0, ""
            self.tabs = [t for t in self.tabs if t["tab_id"] != tid]
            self.agents = [a for a in self.agents if a.get("tab_id") != tid]
            return 0, ""
        return 0, ""

    def _refuse(self, key):
        if key in self.never:
            return True
        if self.stubborn.get(key, 0) > 0:
            self.stubborn[key] -= 1
            return True
        return False

    def closes(self):
        return [c for c in self.calls if c[1] == "close"]


def world(n=7):
    """i<n> 的 lead 與 builder 在 tab t<n>；另有別人的 i8 與使用者自己的 tab。"""
    agents = [
        {"name": f"i{n}-claude-lead", "tab_id": f"t{n}", "pane_id": f"p{n}a", "agent_status": "idle"},
        {"name": f"i{n}-codex-builder", "tab_id": f"t{n}", "pane_id": f"p{n}b", "agent_status": "idle"},
        {"name": "i8-claude-lead", "tab_id": "t8", "pane_id": "p8a", "agent_status": "working"},
    ]
    tabs = [{"tab_id": f"t{n}", "label": f"i{n}"}, {"tab_id": "t8", "label": "i8"}, {"tab_id": "t9", "label": "mine"}]
    return agents, tabs


def cli(argv, **kw):
    buf = io.StringIO()
    with redirect_stdout(buf):
        rc = coordinator.main(argv, **kw)
    return rc, buf.getvalue()


class CloseVerifiedTest(unittest.TestCase):
    def test_closes_own_resources_and_verifies_none_left(self):
        h = StatefulHerdr(*world())
        res = coordinator.close_verified(7, h)
        self.assertEqual(res["residual"], [])
        self.assertTrue(any(x.startswith("tab t7") for x in res["closed"]))
        names = [a["name"] for a in h.agents]
        self.assertEqual(names, ["i8-claude-lead"])
        self.assertEqual([t["tab_id"] for t in h.tabs], ["t8", "t9"])

    def test_other_issues_and_user_tabs_untouched(self):
        h = StatefulHerdr(*world())
        coordinator.close_verified(7, h)
        closed_ids = [c[2] for c in h.closes()]
        self.assertNotIn("t8", closed_ids)
        self.assertNotIn("t9", closed_ids)
        self.assertNotIn("p8a", closed_ids)

    def test_retries_once_when_resource_stays(self):
        h = StatefulHerdr(*world(), stubborn={"t7": 1})
        res = coordinator.close_verified(7, h)
        self.assertEqual(res["residual"], [])
        self.assertEqual([c for c in h.closes() if c[2] == "t7"].__len__(), 2)

    def test_reports_residual_when_still_there_after_retry(self):
        h = StatefulHerdr(*world(), never={"t7"})
        res = coordinator.close_verified(7, h)
        self.assertTrue(res["residual"])
        self.assertTrue(any("i7-claude-lead" in r or "t7" in r for r in res["residual"]))
        self.assertEqual([c for c in h.closes() if c[2] == "t7"].__len__(), 2)   # 只重試一次

    def test_unreadable_herdr_is_reported_not_raised(self):
        def run(argv):
            return 1, "boom"
        res = coordinator.close_verified(7, run)
        self.assertTrue(res["residual"])


def forge_of(kinds):
    """假 forge（#371）：issue -> 判讀結果的 kind；沒列出的 issue 沒有結論。"""
    def f(n):
        k = kinds.get(n)
        return {"kind": k, "handoff_url": URL if k else None, "pr": 12 if k == "done" else None, "pr_state": None}
    return f


class ForgeDoneClosesTest(unittest.TestCase):
    """done 後整組關閉只依 forge 判定（#188、#371）：status --refresh 從 forge 讀到完成才關閉 lead 與 tab。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "s.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)

    def refresh(self, h, kinds, now=50):
        return cli(["status", "--state", self.state, "--refresh"], run=h, now=now, forge=forge_of(kinds))

    def test_done_closes_lead_and_tab_and_records(self):
        h = StatefulHerdr(*world())
        rc, out = self.refresh(h, {7: "done"})
        self.assertEqual(rc, 0)
        self.assertIn("#7 完成", out)
        self.assertEqual([a["name"] for a in h.agents], ["i8-claude-lead"])
        row = coordinator.StatusTable.load(self.state).rows[7]
        self.assertEqual(row["closed"]["at"], 50)
        self.assertEqual(row["closed"]["residual"], [])
        self.assertTrue(row["closed"]["items"])
        self.assertIn("已關閉", out)

    def test_escalations_keep_lead(self):
        for kind in ("needs-decision", "needs-coordinator", "ready-for-human"):
            self.setUp()
            h = StatefulHerdr(*world())
            self.refresh(h, {7: kind})
            self.assertEqual(h.closes(), [], kind)
            self.assertEqual(len(h.agents), 3, kind)

    def test_residual_is_recorded_and_printed(self):
        h = StatefulHerdr(*world(), never={"t7"})
        rc, out = self.refresh(h, {7: "done"})
        row = coordinator.StatusTable.load(self.state).rows[7]
        self.assertTrue(row["closed"]["residual"])
        self.assertIn("殘留", out)

    def test_not_closed_twice(self):
        h = StatefulHerdr(*world())
        self.refresh(h, {7: "done"})
        n_calls = len(h.calls)
        self.refresh(h, {7: "done"}, now=60)
        self.assertEqual(len(h.calls), n_calls)


class StatusRefreshClosesDoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "s.json")

    def test_done_row_not_yet_closed_is_closed_on_refresh(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.on_forge(7, forge_of({7: "done"})(7), 2)
        t.pop_notification()
        t.save(self.state)
        h = StatefulHerdr(*world())
        cli(["status", "--state", self.state, "--refresh"], run=h, now=80)
        self.assertEqual([a["name"] for a in h.agents], ["i8-claude-lead"])
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["closed"]["at"], 80)

    def test_running_row_is_not_closed(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)
        h = StatefulHerdr(*world())
        cli(["status", "--state", self.state, "--refresh"], run=h, now=80)
        self.assertEqual(h.closes(), [])


class SweepTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "s.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.on_forge(7, forge_of({7: "done"})(7), 2)
        t.dispatched(8, 3)
        t.save(self.state)

    def test_lists_only_without_close(self):
        h = StatefulHerdr(*world())
        rc, out = cli(["sweep", "--state", self.state], run=h, now=90)
        self.assertEqual(rc, 0)
        data = json.loads(out.splitlines()[0])
        self.assertEqual([o["issue"] for o in data["orphans"]], [7])
        self.assertEqual(h.closes(), [])

    def test_close_flag_closes_and_records(self):
        h = StatefulHerdr(*world())
        rc, out = cli(["sweep", "--state", self.state, "--close"], run=h, now=90)
        self.assertEqual([a["name"] for a in h.agents], ["i8-claude-lead"])
        row = coordinator.StatusTable.load(self.state).rows[7]
        self.assertEqual(row["closed"]["at"], 90)

    def test_done_list_adds_candidates_not_in_table(self):
        agents, tabs = world(9)
        h = StatefulHerdr(agents, tabs)
        rc, out = cli(["sweep", "--state", self.state, "--done", "9"], run=h, now=90)
        data = json.loads(out.splitlines()[0])
        self.assertIn(9, [o["issue"] for o in data["orphans"]])

    def test_running_issue_is_never_listed(self):
        h = StatefulHerdr(*world())
        rc, out = cli(["sweep", "--state", self.state], run=h, now=90)
        self.assertNotIn(8, [o["issue"] for o in json.loads(out.splitlines()[0])["orphans"]])

    def test_no_orphans_prints_empty_list(self):
        h = StatefulHerdr([], [])
        rc, out = cli(["sweep", "--state", self.state], run=h, now=90)
        self.assertEqual(json.loads(out.splitlines()[0])["orphans"], [])


class PhaseEndKeepsAgentTest(unittest.TestCase):
    """階段結束只寫交接，不關 agent（#233）；整組在 PR 合併或關閉後由收尾一次關閉。退回修正沿用同一個 builder。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def happy(self):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        return d

    @staticmethod
    def closes(cmds):
        return [c for c in cmds if c[:3] == ["herdr", "pane", "close"] or c[:3] == ["herdr", "tab", "close"]]

    def test_finished_stages_do_not_close_or_even_list_agents(self):
        r, d, cmds = tlr.make(self.tmp, drive=self.happy())
        res = r.verify(7)
        self.assertTrue(res["gates_ok"])
        self.assertEqual(self.closes(cmds), [])
        self.assertFalse([c for c in cmds if c[:2] == ["herdr", "agent"]])
        self.assertNotIn("closed_agents", r.ctx)
        self.assertNotIn("close_failed", r.ctx)
        self.assertEqual(len(d.calls), 4)   # builder、spec、standards、tester 都跑完了

    def test_blocked_step_keeps_the_agent(self):
        d = tlr.FakeDrive()
        d.on("builder", (3, {"status": "blocked", "screen": "trust"}))
        r, _, cmds = tlr.make(self.tmp, drive=d)
        with self.assertRaises(tlr.lead_run.WorkerNeedsHuman):   # 認不得的畫面以 needs-coordinator 上報（#380）
            r._builder()
        self.assertEqual(self.closes(cmds), [])

    def test_fix_round_goes_back_to_the_same_builder_without_restart(self):
        r, d, cmds = tlr.make(self.tmp, drive=self.happy())
        r._builder()
        r.fix(7, "1. 補測試")
        names = [c[c.index("--name") + 1] for c in d.calls]
        self.assertEqual(names, ["i7-codex-builder", "i7-codex-builder"])
        self.assertIn("補測試", d.tasks["i7-codex-builder"][-1])
        self.assertNotEqual(d.tasks["i7-codex-builder"][0], d.tasks["i7-codex-builder"][-1])
        self.assertEqual(self.closes(cmds), [])
        self.assertFalse([c for c in cmds if "start" in c])   # lead_run 自己不啟動或重啟 agent；重啟只在 herdr_drive 發現 agent 不在時發生

    def test_runner_has_no_phase_end_close_helper(self):
        self.assertFalse(hasattr(tlr.lead_run.Runner, "_close_agent"))


class CleanupCommentTest(unittest.TestCase):
    def render(self, **extra):
        result = {"results": [{"kind": "pane", "id": "p1", "name": "i7-codex-builder", "status": "done", "output": ""}],
                  "skipped": [], **extra}
        return cleanup.render_comment(7, 12, "abc123", result, "/w/p_ws")

    def test_comment_says_lead_and_tab_closed_by_coordinator(self):
        text = self.render()
        self.assertIn("coordinator", text)
        self.assertIn("i7", text)

    def test_residual_listed_with_reason(self):
        text = self.render(residual=["agent i7-codex-builder"])
        self.assertIn("關閉後仍存在", text)
        self.assertIn("i7-codex-builder", text)

    def test_no_residual_says_none(self):
        text = self.render(residual=[])
        self.assertIn("無殘留", text)

    def test_residual_helper_excludes_lead_and_other_issues(self):
        agents = [{"name": "i7-claude-lead"}, {"name": "i7-codex-builder"}, {"name": "i70-codex-builder"}, {"name": "i8-codex-builder"}]
        self.assertEqual(cleanup.residual_agents(7, agents), ["i7-codex-builder"])


if __name__ == "__main__":
    unittest.main()
