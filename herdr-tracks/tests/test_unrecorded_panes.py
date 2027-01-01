import json
from pathlib import Path
import unittest
from unittest.mock import patch

import _paths  # noqa: F401
import fake_herdr
import team_layout
import test_coordinator_watch
from test_coordinator_stuck import running
from test_close_agents import StatefulHerdr
from test_cleanup_team_close import FakeEnv
from test_ws_code_names import configure_code


def with_other_workspace(herdr, closes):
    other = {"workspace_id": "w2", "tab_id": "w2:t7", "pane_id": "w2:p7", "label": "i7", "name": "sf-i7-tester-r15"}

    def run(argv):
        if argv[1] == "close":
            closes.append(argv[2])
        rc, out = herdr(argv)
        if rc or argv[1] != "list":
            return rc, out
        key = argv[0] + "s"
        rows = [dict(row, workspace_id="w1") for row in json.loads(out)["result"][key]] + [other]
        if "--workspace" in argv:
            wanted = argv[argv.index("--workspace") + 1]
            rows = [row for row in rows if row["workspace_id"] == wanted]
        return 0, json.dumps({"result": {key: rows}})
    return run


class PaneListHerdr(StatefulHerdr):
    def __call__(self, argv):
        rc, out = super().__call__(argv)
        if argv[:2] != ["pane", "list"]:
            return rc, out
        panes = [{k: a[k] for k in ("workspace_id", "tab_id", "pane_id")} for a in self.agents]
        return 0, json.dumps({"result": {"panes": panes}})


def add_foreign_agent(herdr, pane):
    _, out = herdr(["pane", "split", "--pane", pane, "--direction", "down", "--ratio", "0.5"])
    foreign = json.loads(out)["result"]["pane"]["pane_id"]
    herdr.add_agent("sf-i8-tester", foreign)
    return foreign


class WatchUnrecorded(unittest.TestCase):
    poll = test_coordinator_watch.WatchTest.poll

    def setUp(self):
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        self.state = str(Path(self.ws, "state.json"))
        running().save(self.state)
        self.report = {"kind": "done"}
        self.herdr = fake_herdr.FakeHerdr()
        self.tab, lead = self.herdr.add_tab("i7")
        self.herdr.add_agent("sf-i7-lead", lead)
        table = team_layout.new_table(7, self.tab, "w1", None, False, 0.5)
        table["slots"]["lead"] = lead
        team_layout.save_table(Path(self.ws, ".box"), 7, table)
        _, out = self.herdr(["pane", "split", "--pane", lead, "--direction", "right", "--ratio", "0.5"])
        self.pane = json.loads(out)["result"]["pane"]["pane_id"]

    def test_done_closes_unrecorded_tester_and_tab(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        notice = self.poll(100)
        self.assertNotIn(self.tab, self.herdr.tabs, notice)
        self.assertEqual(self.herdr.agents, [])

    def test_done_closes_only_own_panes_in_shared_tab(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        foreign = add_foreign_agent(self.herdr, self.pane)
        notice = self.poll(100)
        self.assertRegex(notice, rf"殘留.*({foreign}|sf-i8-tester)")
        self.assertCountEqual(self.herdr.rects(self.tab)[0], [foreign], notice)
        self.assertEqual([a["name"] for a in self.herdr.agents], ["sf-i8-tester"])

    def test_unknown_pane_survives_and_is_reported(self):
        notice = self.poll(100)
        self.assertIn(self.pane, self.herdr.rects(self.tab)[0])
        self.assertNotIn("殘留：無", notice)
        self.assertIn(self.pane, notice)

    def test_failed_close_reports_unrecorded_tester(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        self.herdr.fail.update({"pane close", "tab close"})
        notice = self.poll(100)
        self.assertRegex(notice, rf"殘留.*({self.pane}|sf-i7-tester-r15)")

    def test_other_agent_in_tab_survives_and_is_reported(self):
        self.herdr.add_agent("sf-i8-tester", self.pane)
        notice = self.poll(100)
        self.assertEqual([a["name"] for a in self.herdr.agents], ["sf-i8-tester"])
        self.assertRegex(notice, rf"殘留.*({self.pane}|sf-i8-tester)")

    @patch.dict("os.environ", HERDR_WORKSPACE_ID="w1")
    def test_done_ignores_same_name_in_other_workspace(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        local, closes = self.herdr, []
        self.herdr = with_other_workspace(local, closes)
        notice = self.poll(100)
        self.assertEqual(local.agents, [], notice)
        self.assertNotIn("w2:", " ".join(closes) + notice)
        self.assertIn("殘留：無", notice)

    @patch.dict("os.environ", HERDR_WORKSPACE_ID="w1")
    def test_watch_sweeps_previously_closed_team_once(self):
        state = running()
        state.on_forge(7, {"kind": "done"}, 1)
        state.on_closed(7, 2, ["tab t1"], [])
        for n in (8, 9, 10):
            state.dispatched(n, 3)
        state.on_forge(9, {"kind": "done"}, 4)
        waiting = {"kind": "needs-decision", "handoff_url": "https://example.invalid/issues/10#issuecomment-3"}
        state.on_forge(10, waiting, 4)
        state.save(self.state)
        pause = {"status": "running", "slug": "demo", "pause": {"reason": "暫停", "basis": "#863"}}
        Path(self.ws, "state.queue.json").write_text(json.dumps({"issues": {"9": pause}, "options": {}}))
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        agents, tabs = [], []
        for ws, n in (("w1", 7), ("w2", 7), ("w1", 8), ("w1", 9), ("w1", 10)):
            tab = f"{ws}:t{n}"
            tabs.append({"workspace_id": ws, "tab_id": tab, "label": f"i{n}"})
            agents.append({"workspace_id": ws, "tab_id": tab, "pane_id": f"{ws}:p{n}",
                           "name": f"sf-i{n}-tester-r15"})
        self.herdr = PaneListHerdr(agents, tabs)
        notices = [self.poll(t, forge={10: waiting}.get) for t in (100, 410)]
        self.assertCountEqual(self.herdr.tabs, tabs[1:])
        self.assertCountEqual(self.herdr.agents, agents[1:])
        self.assertIn("#7", notices[0])
        self.assertNotIn("#7", notices[1])

    @patch.dict("os.environ", HERDR_WORKSPACE_ID="w1")
    def test_watch_without_layout_preserves_agentless_pane(self):
        state = running()
        state.on_forge(7, {"kind": "done"}, 1)
        state.on_closed(7, 2, ["tab t1"], [])
        state.save(self.state)
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        local = self.herdr
        unknown = local.agents.pop()["pane_id"]
        local.add_agent("sf-i7-tester-r15", self.pane)
        self.herdr = with_other_workspace(local, [])
        notice = self.poll(100)
        self.assertEqual(local.agents, [], notice)
        self.assertIn(self.tab, local.tabs, notice)
        self.assertCountEqual(local.rects(self.tab)[0], [unknown])
        self.assertRegex(notice, rf"殘留.*{unknown}")

    @patch.dict("os.environ", HERDR_WORKSPACE_ID="w1")
    def test_watch_without_layout_reports_foreign_agent_once(self):
        state = running()
        state.on_forge(7, {"kind": "done"}, 1)
        state.on_closed(7, 2, ["tab t1"], [])
        state.save(self.state)
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        local = self.herdr
        local.add_agent("sf-i7-tester-r15", self.pane)
        foreign = add_foreign_agent(local, self.pane)
        self.herdr = with_other_workspace(local, [])
        notices = [self.poll(t) for t in (100, 130, 410)]
        self.assertEqual([a["name"] for a in local.agents], ["sf-i8-tester"], notices)
        self.assertRegex(notices[0], rf"#7.*殘留.*({foreign}|sf-i8-tester)")
        self.assertNotIn("#7", "".join(notices[1:]))

    @patch.dict("os.environ", HERDR_WORKSPACE_ID="w1")
    def test_watch_reports_unclosed_residual_once(self):
        state = running()
        state.on_forge(7, {"kind": "done"}, 1)
        state.on_closed(7, 2, ["tab t1"], [])
        state.save(self.state)
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        row = {"workspace_id": "w1", "tab_id": "w1:t7"}
        self.herdr = PaneListHerdr([dict(row, pane_id="w1:p7", name="sf-i7-tester-r15")],
                                   [dict(row, label="i7")], never={"w1:t7", "w1:p7"})
        notices = [self.poll(t) for t in (100, 130, 410)]
        self.assertRegex(notices[0], r"#7.*殘留.*(w1:p7|sf-i7-tester-r15)")
        self.assertNotIn("#7", "".join(notices[1:]))


class CleanupUnrecorded(unittest.TestCase):
    def setUp(self):
        self.env = FakeEnv(_paths.tmpdir())
        configure_code(self.env.ws, "sf")
        self.env.box = str(Path(self.env.ws, ".box"))
        lead, tester = self.env.h.agents
        lead["name"] = "sf-i7-lead"
        tester["name"] = "sf-i7-tester-r15"
        table = team_layout.new_table(7, lead["tab_id"], "w1", None, False, 0.5)
        table["slots"]["lead"] = lead["pane_id"]
        team_layout.save_table(self.env.box, 7, table)

    def test_cleanup_closes_unrecorded_worker_only(self):
        rc, out = self.env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.env.names(), ["sf-i7-lead"])

    def test_cleanup_keeps_unrecorded_lead_and_other_workspace(self):
        table, _ = team_layout.load_table(self.env.box, 7)
        table["slots"].clear()
        team_layout.save_table(self.env.box, 7, table)
        local, closes = self.env.h, []
        self.env.h = with_other_workspace(local, closes)
        rc, out = self.env.main("--closed-unmerged", "--phase", "agents")
        self.assertEqual(closes, [self.env.builder], out)
        self.assertEqual([a["name"] for a in local.agents], ["sf-i7-lead"])
        self.assertEqual(json.loads(out)["residual"], [])
        self.assertEqual(rc, 0, out)

    def check_residual(self, identity):
        comment = Path(self.env.ws, "cleanup.md")
        _, out = self.env.main("--closed-unmerged", "--comment-out", str(comment))
        body = comment.read_text(encoding="utf-8")
        self.assertNotIn("無殘留", body)
        self.assertRegex(body, identity)
        self.assertRegex(str(json.loads(out)["residual"]), identity)
        self.assertIn(self.env.builder, self.env.h.rects("t1")[0])

    def test_cleanup_closes_own_tester_in_shared_tab(self):
        foreign = add_foreign_agent(self.env.h, self.env.builder)
        comment = Path(self.env.ws, "cleanup.md")
        _, out = self.env.main("--closed-unmerged", "--comment-out", str(comment))
        identity = rf"{foreign}|sf-i8-tester"
        body = comment.read_text(encoding="utf-8")
        self.assertNotIn("無殘留", body)
        self.assertRegex(body, identity)
        self.assertRegex(str(json.loads(out)["residual"]), identity)
        self.assertIn(foreign, self.env.h.rects("t1")[0])
        self.assertNotIn(self.env.builder, self.env.h.rects("t1")[0])
        self.assertCountEqual(self.env.names(), ["sf-i7-lead", "sf-i8-tester"])

    def test_cleanup_reports_failed_tester_close(self):
        self.env.h.fail.add("pane close")
        self.check_residual(r"sf-i7-tester-r15|p2")

    def test_cleanup_reports_unidentified_pane(self):
        self.env.h.agents.pop()
        self.check_residual(self.env.builder)
