"""完成即關閉相關 agent 與 tab（#188）：done 後關閉 lead 與 tab、驗證無殘留、孤兒掃描、階段結束關閉。全部以假 herdr 測試。"""
import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "tools"))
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


class ReportClosesOnDoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "s.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(self.state)

    def test_done_closes_lead_and_tab_and_records(self):
        h = StatefulHerdr(*world())
        rc, out = cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], run=h, now=50)
        self.assertEqual(rc, 0)
        self.assertIn("#7 完成", out)
        self.assertEqual([a["name"] for a in h.agents], ["i8-claude-lead"])
        row = coordinator.StatusTable.load(self.state).rows[7]
        self.assertEqual(row["closed"]["at"], 50)
        self.assertEqual(row["closed"]["residual"], [])
        self.assertTrue(row["closed"]["items"])
        self.assertIn("已關閉", out)

    def test_blocked_and_needs_decision_keep_lead(self):
        for line in (f"blocked #7 {URL}", f"needs-decision #7 {URL}", f"needs-owner #7 {URL}"):
            h = StatefulHerdr(*world())
            cli(["report", "--state", self.state, "--line", line], run=h, now=50)
            self.assertEqual(h.closes(), [], line)
            self.assertEqual(len(h.agents), 3, line)

    def test_no_close_flag(self):
        h = StatefulHerdr(*world())
        cli(["report", "--state", self.state, "--line", f"done #7 {URL}", "--no-close"], run=h, now=50)
        self.assertEqual(h.closes(), [])

    def test_residual_is_recorded_and_printed(self):
        h = StatefulHerdr(*world(), never={"t7"})
        rc, out = cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], run=h, now=50)
        row = coordinator.StatusTable.load(self.state).rows[7]
        self.assertTrue(row["closed"]["residual"])
        self.assertIn("殘留", out)

    def test_not_closed_twice(self):
        h = StatefulHerdr(*world())
        cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], run=h, now=50)
        n_calls = len(h.calls)
        cli(["report", "--state", self.state, "--line", f"done #7 {URL}"], run=h, now=60)
        self.assertEqual(len(h.calls), n_calls)


class StatusRefreshClosesDoneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.state = os.path.join(self.tmp, "s.json")

    def test_done_row_not_yet_closed_is_closed_on_refresh(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.on_report(f"done #7 {URL}", 2)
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
        t.on_report(f"done #7 {URL}", 2)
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


class PhaseEndClosesAgentTest(unittest.TestCase):
    """builder、tester、reviewer 在階段結果收齊後立即關閉自己的 agent pane。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()

    def sh_with_agents(self, cmds, agents):
        def sh(argv, timeout=None):
            cmds.append(list(argv))
            if argv[:3] == ["herdr", "agent", "list"]:
                return 0, json.dumps({"result": {"agents": agents}})
            return 0, ""
        return sh

    def happy(self):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("review-spec", tlr.ok(tlr.finding("spec")))
        d.on("review-standards", tlr.ok(tlr.finding("standards")))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        return d

    def test_each_finished_agent_pane_is_closed(self):
        r, d, cmds = tlr.make(self.tmp, drive=self.happy())
        agents = [{"name": n, "pane_id": f"p-{n}"} for n in
                  ("i7-codex-builder", "i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester")]
        r.sh = self.sh_with_agents(cmds, agents)
        r.verify(7)
        closed = [c[3] for c in cmds if c[:3] == ["herdr", "pane", "close"]]
        self.assertEqual(sorted(closed), sorted(f"p-{a['name']}" for a in agents))

    def test_failed_step_does_not_close(self):
        d = tlr.FakeDrive()
        d.on("builder", (3, {"status": "blocked", "screen": "trust"}))
        r, _, cmds = tlr.make(self.tmp, drive=d)
        r.sh = self.sh_with_agents(cmds, [{"name": "i7-codex-builder", "pane_id": "pb"}])
        with self.assertRaises(tlr.lead_run.Waiting):
            r._builder()
        self.assertFalse([c for c in cmds if c[:3] == ["herdr", "pane", "close"]])

    def test_close_failure_does_not_break_the_step(self):
        r, d, cmds = tlr.make(self.tmp, drive=self.happy())

        def sh(argv, timeout=None):
            cmds.append(list(argv))
            if argv[:2] == ["herdr", "agent"]:
                raise OSError("herdr 不見了")
            return 0, ""
        r.sh = sh
        res = r.verify(7)
        self.assertTrue(res["gates_ok"])
        self.assertTrue(r.ctx.get("close_failed"))

    def test_only_own_named_agent_is_closed(self):
        r, d, cmds = tlr.make(self.tmp, drive=self.happy())
        agents = [{"name": "i7-codex-builder", "pane_id": "pb"}, {"name": "i70-codex-builder", "pane_id": "p70"},
                  {"name": "mine", "pane_id": "pm"}]
        r.sh = self.sh_with_agents(cmds, agents)
        r.verify(7)
        closed = [c[3] for c in cmds if c[:3] == ["herdr", "pane", "close"]]
        self.assertIn("pb", closed)
        self.assertNotIn("p70", closed)
        self.assertNotIn("pm", closed)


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
