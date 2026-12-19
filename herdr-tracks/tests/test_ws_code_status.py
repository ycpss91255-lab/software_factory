import os
from pathlib import Path
from unittest.mock import patch

from fake_herdr import FakeHerdr
from init_helpers import fake_gh_login
from test_herdr_space import DispatchCase
from test_ws_code_names import configure_code
import coordinator
import team_layout


def setUpModule():
    fake_gh_login()


class WorkspaceRefresh(DispatchCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, HERDR_PANE_ID=""))
        self.state = str(Path(self.tmp, "state.json"))
        self.herdr = FakeHerdr()

    def refresh(self, kind):
        return coordinator.main(["status", "--refresh", "--state", self.state],
                                run=self.herdr, forge=lambda n: {"kind": kind}, now=200)

    def test_refresh_uses_dispatched_workspace_for_status_and_close(self):
        configure_code(self.ws, "sf")
        self.configure("project")
        rc = coordinator.main(["dispatch", *self.args, "--state", self.state], run=self.herdr,
                              launcher=lambda *args, **kw: "sf-i7-lead", now=100)
        self.assertEqual(rc, 0, self.out.getvalue())
        local, pane = self.herdr.add_tab("i7")
        self.herdr.add_agent("sf-i7-lead", pane)
        table = team_layout.new_table(7, local, "w7", None, False, 0.5)
        table["slots"]["lead"] = pane
        team_layout.save_table(Path(self.ws, ".box"), 7, table)
        _, outside = self.herdr.add_tab("i7")
        self.herdr.add_agent("i7-claude-lead", outside)
        self.herdr.agents[-1]["agent_status"] = "blocked"
        self.assertEqual(self.refresh(None), 0)
        with self.subTest(stage="live"):
            self.assertIn("| #7 | 進行中 |", self.out.getvalue())
        self.assertEqual(self.refresh("done"), 0)
        self.assertIn("| #7 | 完成 |", self.out.getvalue())
        self.assertEqual([c for c in self.herdr.calls if c[1] == "close"], [["tab", "close", local]])

    def test_refresh_without_workspace_reports_error_before_closing(self):
        table = coordinator.StatusTable()
        table.dispatched(7, 100)
        table.save(self.state)
        for name in ("sf-i7-lead", "base-i7-lead", "i7-claude-lead"):
            _, outside = self.herdr.add_tab("i7")
            self.herdr.add_agent(name, outside)
        rc = self.refresh("done")
        self.assertEqual([c for c in self.herdr.calls if c[1] == "close"], [])
        self.assertNotEqual(rc, 0)
        self.assertRegex(self.out.getvalue() + self.err.getvalue(), r"工作區|--ws|--box|workspace")
