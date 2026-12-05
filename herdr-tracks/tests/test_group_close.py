"""agent 整組關閉（#233）：PR 合併或關閉後一次關閉該 issue 所有 i<n>-* 的 agent 與 pane（先於刪 worktree），lead 與 tab 留給 coordinator；
blocked、needs-decision 整組保留並在狀態表標示。全部以假 herdr 測試，不連 herdr 與 GitHub。"""
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import cleanup  # noqa: E402
import coordinator  # noqa: E402
from test_cleanup import agent, cmds, mkplan, tab  # noqa: E402
from test_close_agents import URL, StatefulHerdr, cli, world  # noqa: E402

GROUP = [agent("i7-claude-lead", "w1:p1", "w1:t7"), agent("i7-codex-builder", "w1:p2", "w1:t7"),
         agent("i7-claude-tester", "w1:p3", "w1:t7"), agent("i7-claude-review-spec", "w1:p4", "w1:t7"),
         agent("i7-agy-researcher", "w1:p5", "w1:t7")]


class CleanupClosesTheGroupTest(unittest.TestCase):
    def plan(self, **kw):
        args = dict(agents=GROUP + [agent("i70-codex-builder", "w1:p9", "w1:t70")], tabs=[tab("w1:t7", "i7", 5), tab("w1:t70", "i70")])
        args.update(kw)
        return mkplan(**args)

    def test_every_non_lead_agent_pane_is_closed(self):
        p = self.plan()
        for pane in ("w1:p2", "w1:p3", "w1:p4", "w1:p5"):
            self.assertIn(["herdr", "pane", "close", pane], cmds(p), pane)

    def test_lead_and_its_tab_are_left_to_the_coordinator(self):
        p = self.plan()
        self.assertNotIn(["herdr", "pane", "close", "w1:p1"], cmds(p))
        self.assertNotIn(["herdr", "tab", "close", "w1:t7"], cmds(p))
        self.assertTrue(any("coordinator" in s["reason"] and "w1:t7" in s["what"] for s in p["skipped"]), p["skipped"])

    def test_agents_are_closed_before_the_worktree_is_removed(self):
        kinds = [i["kind"] for i in self.plan()["items"]]
        self.assertEqual(kinds, ["pane", "pane", "pane", "pane", "worktree"])

    def test_tab_without_a_lead_is_closed_as_before(self):
        p = self.plan(agents=GROUP[1:], tabs=[tab("w1:t7", "i7", 4)])
        self.assertIn(["herdr", "tab", "close", "w1:t7"], cmds(p))

    def test_other_issues_are_untouched_even_with_a_shared_prefix(self):
        p = mkplan(issue=3, branch="feat/3-demo",
                   agents=[agent("i3-codex-builder", "w1:p2", "w1:t3"), agent("i31-codex-builder", "w1:p9", "w1:t31"), agent("i31-claude-lead", "w1:p8", "w1:t31")],
                   tabs=[tab("w1:t3", "i3"), tab("w1:t31", "i31", 2)])
        flat = str(cmds(p))
        for x in ("w1:p9", "w1:p8", "w1:t31"):
            self.assertNotIn(x, flat)
        self.assertIn(["herdr", "tab", "close", "w1:t3"], cmds(p))

    def test_machine_prefix_applies_to_each_pane_close(self):
        p = self.plan(machine="Win")
        self.assertIn(["herdr", "--machine", "Win", "pane", "close", "w1:p2"], cmds(p))

    def test_execute_closes_panes_then_runs_the_worktree_step(self):
        order = []

        def run(cmd):
            order.append("pane" if "pane" in cmd else "worktree" if cmd[0] == "bash" else "other")
            return 0, "已刪除：<ws>/.worktree/feat-7-demo" if cmd[0] == "bash" else "ok"
        cleanup.execute(self.plan(), run, dry_run=False, exists=lambda x: False)
        self.assertEqual(order, ["pane", "pane", "pane", "pane", "worktree"])


class StatusTableShowsRetentionTest(unittest.TestCase):
    def table(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.dispatched(8, 1)
        t.dispatched(9, 1)
        t.blocked(7, 2)
        t.on_forge(8, {"kind": "needs-decision", "handoff_url": URL}, 2)
        t.on_forge(9, {"kind": "done", "handoff_url": URL}, 2)
        return t

    def rows(self, t):
        return {int(line.split("|")[1].strip("# ")): line for line in t.render().splitlines()[2:]}

    def test_header_has_a_resource_column(self):
        self.assertIn("資源", self.table().render().splitlines()[0])

    def test_blocked_and_needs_decision_are_marked_as_kept_with_the_reason(self):
        rows = self.rows(self.table())
        self.assertIn("保留", rows[7])
        self.assertIn("被擋", rows[7].split("保留", 1)[1])
        self.assertIn("保留", rows[8])
        self.assertIn("需要決定", rows[8].split("保留", 1)[1])

    def test_done_row_shows_closed_after_the_group_is_closed(self):
        t = self.table()
        self.assertNotIn("已關閉", self.rows(t)[9])
        t.on_closed(9, 3, ["tab t9"], [])
        self.assertIn("已關閉", self.rows(t)[9])
        t.on_closed(9, 4, [], ["agent i9-codex-builder"])
        self.assertIn("殘留", self.rows(t)[9])


class SweepAndCloseFollowTheRuleTest(unittest.TestCase):
    def test_sweep_never_lists_blocked_or_needs_decision_issues(self):
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.blocked(7, 2)
        t.dispatched(8, 1)
        t.on_forge(8, {"kind": "needs-decision", "handoff_url": URL}, 2)
        agents, tabs = [], []
        for n in (7, 8):
            a, tb = world(n)
            agents += [x for x in a if x["name"].startswith(f"i{n}-")]
            tabs += [x for x in tb if x["label"] == f"i{n}"]
        h = StatefulHerdr(agents, tabs)
        self.assertEqual(coordinator.sweep(t, h), [])
        self.assertEqual(h.closes(), [])

    def test_closing_i3_leaves_i31_alone(self):
        agents = [{"name": "i3-claude-lead", "tab_id": "t3", "pane_id": "p3a"}, {"name": "i3-codex-builder", "tab_id": "t3", "pane_id": "p3b"},
                  {"name": "i31-claude-lead", "tab_id": "t31", "pane_id": "p31a"}, {"name": "i31-codex-builder", "tab_id": "t31", "pane_id": "p31b"}]
        h = StatefulHerdr(agents, [{"tab_id": "t3", "label": "i3"}, {"tab_id": "t31", "label": "i31"}])
        res = coordinator.close_verified(3, h)
        self.assertEqual(res["residual"], [])
        self.assertEqual(sorted(a["name"] for a in h.agents), ["i31-claude-lead", "i31-codex-builder"])
        self.assertEqual([t["tab_id"] for t in h.tabs], ["t31"])

    def test_done_report_still_closes_lead_and_tab_after_the_group(self):
        import tempfile
        state = os.path.join(tempfile.mkdtemp(), "s.json")
        t = coordinator.StatusTable()
        t.dispatched(7, 1)
        t.save(state)
        h = StatefulHerdr(*world())
        rc, out = cli(["status", "--state", state, "--refresh"], run=h, now=50,
                      forge=lambda n: {"kind": "done" if n == 7 else None, "handoff_url": URL})   # forge 判定完成（#371）
        self.assertEqual(rc, 0)
        self.assertEqual([a["name"] for a in h.agents], ["i8-claude-lead"])
        self.assertEqual([t["tab_id"] for t in h.tabs], ["t8", "t9"])


if __name__ == "__main__":
    unittest.main()
