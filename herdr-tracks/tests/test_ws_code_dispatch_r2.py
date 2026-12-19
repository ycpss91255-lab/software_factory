import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code


def setUpModule():
    fake_gh_login()


class DispatchSameIssue(DispatchCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.configure("project")
        self.agents = [{"name": "base-i7-lead", "workspace_id": "w1", "tab_id": "t8", "pane_id": "p8"}]
        self.panes = [{"label": "sf-i7-lead", "workspace_id": "w1", "tab_id": "t9", "pane_id": "p9"}]
        self.starts = []
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                if argv[1:3] == ["agent", "start"]:
                    self.starts.append(argv[3])
                if argv[1:3] in (["agent", "list"], ["pane", "list"]):
                    data = {"agents": self.agents, "panes": self.panes}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": data}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_other_workspace_same_issue_does_not_block_lead(self):
        rc = self.dispatch()
        self.assertEqual(rc, 0, self.out.getvalue() + self.err.getvalue())
        self.assertEqual(self.starts, ["sf-i7-lead"])
