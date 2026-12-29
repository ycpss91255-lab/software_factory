import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code
import team_layout


def setUpModule():
    fake_gh_login()


class DispatchConflict(DispatchCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.configure("project")
        self.agents = []
        self.panes = []
        self.starts = []
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                if argv[1:3] == ["agent", "start"]:
                    self.starts.append(argv)
                if argv[1:3] == ["pane", "run"] and "lead_run.py" in argv[-1]:
                    self.starts.append(argv)
                if argv[1:3] in (["agent", "list"], ["pane", "list"]):
                    data = {"agents": self.agents, "panes": self.panes}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": data}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def assert_blocked(self, name, space, workspace):
        rc = self.dispatch()
        output = self.out.getvalue() + self.err.getvalue()
        self.assertEqual(self.starts, [])
        self.assertNotEqual(rc, 0)
        self.assertIn(name, output)
        self.assertTrue(space in output or workspace in output, output)

    def test_foreign_builder_blocks_even_lead_start(self):
        self.agents.append({"name": "sf-i7-builder", "workspace_id": "w1", "tab_id": "t8", "pane_id": "p8"})
        self.assert_blocked("sf-i7-builder", "env", "w1")

    def test_same_space_label_on_another_pane_blocks_start(self):
        self.panes.append({"label": "sf-i7-lead", "workspace_id": "w7", "tab_id": "t8", "pane_id": "p8"})
        self.assert_blocked("sf-i7-lead", "project", "w7")

    def assert_moved_builder_blocked(self):
        table = team_layout.new_table(7, "t1", "w7", None, False, 0.5)
        table.update(slots={"lead": "p1", "builder": "p2"}, column=["builder"])
        team_layout.save_table(str(Path(self.ws, ".box")), 7, table)
        rc = self.dispatch()
        self.assertEqual((rc, self.starts), (8, []))
        error = json.loads(self.out.getvalue())["error"]
        self.assertIn("sf-i7-builder", error)
        self.assertRegex(error, r"\b(w7|project)\b")

    def test_builder_agent_on_unregistered_tab_blocks_start(self):
        self.agents.append({"name": "sf-i7-builder", "workspace_id": "w7", "tab_id": "t9", "pane_id": "p2"})
        self.assert_moved_builder_blocked()

    def test_builder_label_on_unregistered_tab_blocks_start(self):
        self.panes.append({"label": "sf-i7-builder", "workspace_id": "w7", "tab_id": "t9", "pane_id": "p2"})
        self.assert_moved_builder_blocked()
