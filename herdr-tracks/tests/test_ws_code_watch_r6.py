import json
import os
from pathlib import Path
from unittest.mock import patch

from fake_herdr import FakeHerdr
from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code
import coordinator


def setUpModule():
    fake_gh_login()


class WorkspaceWatchState(DispatchCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, HERDR_PANE_ID=""))
        self.state = str(Path(self.tmp, "state.json"))
        self.herdr = FakeHerdr()
        self.waits = []

    def run_herdr(self, argv):
        if argv[:2] == ["agent", "wait"]:
            self.waits.append(argv[2])
            return 0, json.dumps({"result": {"agent": {"agent_status": "working"}}})
        return self.herdr(argv)

    def add_lead(self, name):
        _, pane = self.herdr.add_tab("i7")
        self.herdr.add_agent(name, pane)

    def watch(self):
        return coordinator.main(["watch", "--issue", "7", "--state", self.state],
                                run=self.run_herdr, forge=lambda n: None, now=200)

    def test_watch_without_flags_uses_dispatched_workspace(self):
        configure_code(self.ws, "sf")
        self.configure("project")
        rc = coordinator.main(["dispatch", *self.args, "--state", self.state], run=self.herdr,
                              launcher=lambda *args, **kw: "sf-i7-lead", now=100)
        self.assertEqual(rc, 0, self.out.getvalue())
        self.add_lead("i7-claude-lead")
        self.add_lead("sf-i7-lead")
        self.assertEqual(self.watch(), 0, self.out.getvalue())
        self.assertEqual(self.waits, ["sf-i7-lead"])

    def test_watch_without_workspace_reports_error_instead_of_guessing(self):
        table = coordinator.StatusTable()
        table.dispatched(7, 100)
        table.save(self.state)
        for name in ("sf-i7-lead", "base-i7-lead", "i7-claude-lead"):
            self.add_lead(name)
        rc = self.watch()
        self.assertEqual(self.waits, [])
        self.assertNotEqual(rc, 0)
        self.assertRegex(self.out.getvalue() + self.err.getvalue(), r"工作區|--ws|--box|workspace")
