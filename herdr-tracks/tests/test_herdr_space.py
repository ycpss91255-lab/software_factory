import io
import json
import os
import subprocess
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import patch

from init_helpers import WsCase, complete_marker, fake_gh_login
from test_use_check_coordinator import CFG

import coordinator
import guided
import team_layout


def setUpModule():
    fake_gh_login()


class SpaceCase(WsCase):
    def setUp(self):
        super().setUp()
        self.record = Path(guided.settings_path(self.ws, "herdr_space"))
        self.spaces = [{"workspace_id": "w1", "label": "env"}, {"workspace_id": "w7", "label": "project"}]
        run = subprocess.run

        def fake_run(argv, *args, **kwargs):
            if isinstance(argv, list) and os.path.basename(argv[0]) == "herdr":
                self.assertEqual(argv[1:], ["workspace", "list"])
                data = json.dumps({"result": {"workspaces": self.spaces}})
                return subprocess.CompletedProcess(argv, 0, data, "")
            return run(argv, *args, **kwargs)

        self.enterContext(patch.object(subprocess, "run", fake_run))

    def configure(self, value):
        self.record.parent.mkdir(parents=True, exist_ok=True)
        self.record.write_text(json.dumps({"key": "herdr_space", "value": value}), encoding="utf-8")


class DispatchSpaceTest(SpaceCase):
    def test_dispatch_routes_lead_to_configured_space(self):
        self.configure("project")
        complete_marker(self.ws, home=self.home)
        cfg = Path(self.tmp, "config.toml")
        cfg.write_text(CFG, encoding="utf-8")
        argv = ["dispatch", "--config", str(cfg), "--issue", "7", "--slug", "demo", "--ws", self.ws,
                "--cwd", self.tmp, "--state", os.path.join(self.tmp, "state.json")]
        with patch.dict(os.environ, HOME=self.home, HERDR_WORKSPACE_ID="w1"), \
                patch.object(team_layout, "ensure_slot", side_effect=SystemExit("slot")) as slot, \
                redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            with self.assertRaisesRegex(SystemExit, "slot"):
                coordinator.main(argv, now=100)
        self.assertEqual(slot.call_args.kwargs["workspace"], "w7")
