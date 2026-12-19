from init_helpers import WsCase
from test_ws_code_names import configure_code
import cleanup


class WorkspaceCleanup(WsCase):
    def test_only_local_issue_panes_are_closed(self):
        configure_code(self.ws, "sf")
        names = ["sf-i680-lead", "sf-i680-review-spec-r2", "base-i680-builder",
                 "sf-i6800-builder", "i680-codex-builder", "sf-i680-builder"]
        agents = [{"name": name, "pane_id": f"p{i}", "tab_id": "t1"} for i, name in enumerate(names)]
        result = cleanup.plan(680, "MERGED", agents, [{"tab_id": "t1", "label": "i680"}],
                              self.ws, "feat/680-demo", "prune")
        self.assertCountEqual([(i["kind"], i["id"]) for i in result["items"] if i["kind"] in ("tab", "pane")],
                              [("pane", "p1"), ("pane", "p5")])
