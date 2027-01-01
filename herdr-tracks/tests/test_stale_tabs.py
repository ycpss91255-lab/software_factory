import json
import os
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, state_file
from test_close_agents import StatefulHerdr, cli
from test_ws_code_names import configure_code


class StaleTabs(WsCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.state = Path(state_file(self.ws))
        self.herdr = StatefulHerdr()
        for tab, issue, code in (("w1:t1", 395, "sf"), ("w2:t2", 395, "sf"),
                                 ("w1:t3", 39, "sf"), ("w1:t4", 3950, "sf"),
                                 ("w1:t5", 395, "pilot"), ("w1:t6", 395, "sf")):
            space = tab.split(":")[0]
            self.herdr.tabs.append(dict(tab_id=tab, workspace_id=space, label=f"i{issue}"))
            self.herdr.agents.append(dict(name=f"{code}-i{issue}-lead", workspace_id=space,
                                          tab_id=tab, pane_id=tab.replace(":t", ":p")))
        self.herdr.agents[-1]["name"] = "sf-i39-builder"

    def output(self, command, *args):
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w1"):
            rc, out = cli([command, "--ws", self.ws, "--state", str(self.state), *args],
                          run=self.herdr, forge=lambda n: None)
        self.assertEqual(rc, 0, out)
        return out

    def test_sweep_missing_row_requires_done_and_lists_only_local_team(self):
        self.assertEqual(json.loads(self.output("sweep"))["orphans"], [])
        rows = json.loads(self.output("sweep", "--done", "395"))["orphans"]
        self.assertEqual([row["issue"] for row in rows], [395])
        self.assertCountEqual(rows[0]["items"], ["agent sf-i395-lead", "tab w1:t1"])
        self.assertEqual(self.herdr.closes(), [])

    def completed(self, **fields):
        row = dict(state="完成", updated=2, **fields)
        self.state.write_text(json.dumps({"rows": {"395": row}, "pending": []}), encoding="utf-8")

    def test_sweep_close_rechecks_previous_clean_record_and_protects_shared_tab(self):
        self.completed(closed={"at": 1, "items": ["tab w1:t1A"], "residual": []})
        self.herdr.agents.append(dict(name="sf-i395-builder", workspace_id="w1",
                                      tab_id="w1:t6", pane_id="w1:p7"))
        report = self.output("sweep", "--close")
        self.assertRegex(report, r"關閉 #395：已關閉 [^；]*tab w1:t1\b")
        self.assertNotIn("tab w1:t6", report)
        self.assertIn(["tab", "close", "w1:t1"], self.herdr.closes())
        for call in self.herdr.closes():
            self.assertIn(call[2], {"w1:t1", "w1:p7"})

    def test_refresh_reports_surviving_lead_and_tab_after_close(self):
        self.completed(handoff_url="https://example.invalid/issues/395")
        self.herdr.never.update({"w1:t1", "w1:p1"})
        report = self.output("status", "--refresh")
        self.assertIn("關閉 #395", report)
        residual = report.split("殘留：", 1)[-1].splitlines()[0]
        self.assertIn("agent sf-i395-lead", residual)
        self.assertIn(["tab", "close", "w1:t1"], self.herdr.closes())
        self.assertIn("tab w1:t1", residual)
        self.assertNotIn("w2:", residual)
