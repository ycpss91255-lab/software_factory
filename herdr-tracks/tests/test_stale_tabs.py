import json
import os
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase
from test_close_agents import StatefulHerdr, cli
from test_ws_code_names import configure_code


class StaleTabs(WsCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.state = Path(self.tmp, "state.json")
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
