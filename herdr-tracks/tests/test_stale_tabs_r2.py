import json
import os
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, state_file
from test_close_agents import StatefulHerdr, cli
from test_ws_code_names import configure_code


class StaleTabsStateRows(WsCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.state = Path(state_file(self.ws))
        self.herdr = StatefulHerdr()
        for tab, label, name in (("w1:t1", "i395", "sf-i395-lead"), ("w2:t2", "i395", "sf-i395-lead"),
                                 ("w1:t3", "i39", "sf-i39-lead"), ("w1:t4", "i3950", "sf-i3950-lead"),
                                 ("w1:t5", "i395", "pilot-i395-lead"), ("w1:t6", "i395", "sf-i39-builder")):
            space = tab.split(":")[0]
            self.herdr.tabs.append(dict(tab_id=tab, workspace_id=space, label=label))
            self.herdr.agents.append(dict(name=name, workspace_id=space, tab_id=tab,
                                          pane_id=tab.replace(":t", ":p"), agent_status="idle"))

    def rows(self, **states):
        rows = {n.lstrip("i"): dict(state=state, updated=2, handoff_url=None) for n, state in states.items()}
        self.state.write_text(json.dumps({"rows": rows, "pending": []}), encoding="utf-8")

    def output(self, *args):
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w1"):
            rc, out = cli([*args, "--ws", self.ws, "--state", str(self.state)],
                          run=self.herdr, forge=lambda n: None)
        self.assertEqual(rc, 0, out)
        return out

    def test_sweep_lists_only_completed_rows(self):
        self.rows(i395="完成", i39="進行中", i3950="需要決定")
        orphans = json.loads(self.output("sweep"))["orphans"]
        self.assertEqual([row["issue"] for row in orphans], [395])
        self.assertCountEqual(orphans[0]["items"], ["agent sf-i395-lead", "tab w1:t1"])
        self.assertEqual(self.herdr.closes(), [])

    def test_refresh_closes_only_completed_local_team(self):
        self.rows(i395="完成")
        report = self.output("status", "--refresh")
        self.assertRegex(report, r"關閉 #395：已關閉 [^；]*tab w1:t1\b[^；]*；殘留：無")
        self.assertEqual([tab["tab_id"] for tab in self.herdr.tabs], ["w2:t2", "w1:t3", "w1:t4", "w1:t5", "w1:t6"])
        self.assertEqual([agent["pane_id"] for agent in self.herdr.agents],
                         ["w2:p2", "w1:p3", "w1:p4", "w1:p5", "w1:p6"])

    def test_sweep_close_records_surviving_resources_in_status(self):
        self.rows(i395="完成")
        self.herdr.never.update({"w1:t1", "w1:p1"})
        self.output("sweep", "--close")
        report = self.output("status")
        self.assertRegex(report, r"\| #395 \| 完成 \|.*\| 殘留 2 項 \|")
