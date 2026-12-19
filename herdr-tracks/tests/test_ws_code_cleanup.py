from pathlib import Path

from init_helpers import WsCase
from test_ws_code_names import configure_code
import cleanup
import team_layout


class WorkspaceCleanup(WsCase):
    def test_no_table_does_not_authorize_closing_a_matching_tab(self):
        configure_code(self.ws, "sf")
        agents = [{"name": "sf-i680-builder", "pane_id": "p1", "tab_id": "t1"}]
        result = cleanup.plan(680, "MERGED", agents, [{"tab_id": "t1", "label": "i680"}],
                              self.ws, "feat/680-demo", "prune", box=str(Path(self.ws, ".box")))
        self.assertEqual([i for i in result["items"] if i["kind"] in ("tab", "pane")], [])

    def test_only_local_issue_panes_are_closed(self):
        configure_code(self.ws, "sf")
        names = ["sf-i680-lead", "sf-i680-review-spec-r2", "base-i680-builder",
                 "sf-i6800-builder", "i680-codex-builder", "sf-i680-builder",
                 "sf-i680-review-spec-r3", "sf-i680-tester"]
        box = str(Path(self.ws, ".box"))
        table = team_layout.new_table(680, "t1", "w1", None, False, 0.5)
        table.update(slots={"lead": "p0", "reviewer-spec": "p1", "builder": "p5"},
                     column=["reviewer-spec", "builder"])
        team_layout.save_table(box, 680, table)
        agents = [{"name": name, "pane_id": f"p{i}", "tab_id": "t1"} for i, name in enumerate(names)]
        result = cleanup.plan(680, "MERGED", agents, [{"tab_id": "t1", "label": "i680"}],
                              self.ws, "feat/680-demo", "prune", box=box)
        self.assertCountEqual([(i["kind"], i["id"]) for i in result["items"] if i["kind"] in ("tab", "pane")],
                              [("pane", "p1"), ("pane", "p5")])
