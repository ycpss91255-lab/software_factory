import json
import subprocess
from pathlib import Path
from unittest.mock import patch

from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code

OTHER_EXIT_CODES = (0, 1, 2, 5, 6, 7)


def setUpModule():
    fake_gh_login()


class ConflictExitCode(DispatchCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.configure("project")
        agents = [{"name": "sf-i7-lead", "workspace_id": "w1", "tab_id": "t8", "pane_id": "p8"}]
        run = subprocess.run

        def fake(argv, *args, **kwargs):
            if isinstance(argv, list) and Path(argv[0]).name == "herdr":
                if argv[1:3] in (["agent", "list"], ["pane", "list"]):
                    data = {"agents": agents, "panes": []}
                    return subprocess.CompletedProcess(argv, 0, json.dumps({"result": data}), "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake))

    def test_conflict_has_its_own_exit_code(self):
        rc = self.dispatch()
        self.assertNotIn(rc, OTHER_EXIT_CODES, self.out.getvalue() + self.err.getvalue())
