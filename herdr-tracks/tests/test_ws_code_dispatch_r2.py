import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code
from fake_herdr import FakeHerdr
import team_layout


def setUpModule():
    fake_gh_login()


class DispatchSameIssue(DispatchCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.configure("project")
        self.agents = [{"name": "base-i7-lead", "workspace_id": "w1", "tab_id": "t8", "pane_id": "p8"}]
        self.panes = [{"label": "sf-i7-lead", "workspace_id": "w1", "tab_id": "t9", "pane_id": "p9"}]
        self.events = []
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                if argv[1:3] == ["agent", "start"]:
                    self.events.append(argv[1:4])
                if argv[1:3] == ["pane", "run"] and "lead_run.py" in argv[-1]:
                    self.events.append(argv[1:4])
                if argv[1:3] in (["agent", "list"], ["pane", "list"]):
                    data = {"agents": self.agents, "panes": self.panes}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": data}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_other_workspace_same_issue_does_not_block_lead(self):
        rc = self.dispatch()
        self.assertEqual(rc, 0, self.out.getvalue() + self.err.getvalue())
        self.assert_workspace("w7")
        self.assertEqual(json.loads(self.out.getvalue())["agent"], "sf-i7-lead")
        self.assertEqual(self.events, [["pane", "run", "p1"]])

    def test_dispatch_replaces_legacy_lead_without_closing_team_tab(self):
        self.assert_legacy_lead_replaced()

    def test_dispatch_from_coordinator_in_another_workspace_replaces_legacy_lead(self):
        self.spaces.append({"workspace_id": "w9", "label": "control"})
        with patch.dict(os.environ, HERDR_WORKSPACE_ID="w9", HERDR_PANE_ID="w9:p0"):
            self.assert_legacy_lead_replaced(coordinator={"name": "sf-coordinator", "workspace_id": "w9",
                                                          "tab_id": "w9:t0", "pane_id": "w9:p0", "cwd": self.tmp})

    def assert_legacy_lead_replaced(self, coordinator=None):
        herdr = FakeHerdr()
        tab, old = herdr.add_tab("i7")
        herdr.add_agent("i7-claude-lead", old)
        herdr.agents[0]["workspace_id"] = "w7"
        if coordinator:
            herdr.agents.append(coordinator)
        _, result = herdr(["pane", "split", "--pane", old, "--direction", "right"])
        builder = json.loads(result)["result"]["pane"]["pane_id"]
        table = team_layout.new_table(7, tab, "w7", None, False, 0.5)
        table.update(slots={"lead": old, "builder": builder}, column=["builder"])
        team_layout.save_table(str(Path(self.ws, ".box")), 7, table)
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                op = argv[1:3]
                if op in (["pane", "close"], ["tab", "close"]):
                    self.events.append(argv[1:4])
                if op == ["agent", "list"] or (argv[1] in ("pane", "tab") and argv[2] in
                        ("list", "close", "create", "split", "layout", "swap", "resize")):
                    rc, data = herdr(argv[1:])
                    return subprocess.CompletedProcess(argv, rc, data, "")
            return run(argv, *args, **kwargs)

        with patch.object(subprocess, "run", fake):
            rc = self.dispatch()
        self.assertEqual(rc, 0, self.out.getvalue() + self.err.getvalue())
        self.assertEqual(json.loads(self.out.getvalue())["agent"], "sf-i7-lead")
        self.assertIn(builder, herdr.rects(tab)[0])
        panes = set(herdr.rects(tab)[0]) - {builder}
        self.assertEqual(len(panes), 1)
        self.assertEqual(self.events, [["pane", "close", old], ["pane", "run", panes.pop()]])
