import json
from pathlib import Path

from init_helpers import WsCase
from fake_herdr import FakeHerdr
from test_ws_code_names import configure_code
import team_layout


class LabelLayout(WsCase):
    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.box = str(Path(self.ws, ".box"))
        self.herdr = FakeHerdr()
        self.labels = {}

    def run_herdr(self, args):
        if args[:2] == ["pane", "rename"]:
            self.labels[args[2]] = args[3]
            return 0, json.dumps({"result": {}})
        rc, out = self.herdr(args)
        if args[:2] == ["pane", "list"]:
            data = json.loads(out)
            for row in data["result"]["panes"]:
                row["label"] = self.labels.get(row["pane_id"], "")
            out = json.dumps(data)
        return rc, out

    def ensure(self, role):
        return team_layout.ensure_slot("i680", role, self.box, run=self.run_herdr)["pane_id"]

    def test_created_panes_get_role_labels(self):
        lead = self.ensure("lead")
        builder = self.ensure("builder")
        self.assertEqual(self.labels, {lead: "sf-i680-lead", builder: "sf-i680-builder"})

    def test_recorded_tab_wins_over_earlier_similarly_named_agent(self):
        _, outside = self.herdr.add_tab("i680")
        lead = self.ensure("lead")
        self.herdr.add_agent("sf-i680-lead", outside)
        self.labels[lead] = "changed"
        try:
            selected = self.ensure("lead")
        except team_layout.TeamLayoutError as exc:
            self.fail(f"位置表已記錄仍存在的 lead：{exc}")
        self.assertEqual(selected, lead)
        self.assertEqual(self.labels, {lead: "sf-i680-lead"})

    def test_ensure_and_rebalance_repair_renamed_pane(self):
        self.ensure("lead")
        pane = self.ensure("builder")
        self.herdr.add_agent("sf-i680-builder", pane)
        for action in ("ensure", "rebalance"):
            with self.subTest(action=action):
                self.labels[pane] = "changed"
                if action == "ensure":
                    self.ensure("builder")
                else:
                    team_layout.rebalance("i680", self.box, run=self.run_herdr)
                self.assertEqual(self.labels[pane], "sf-i680-builder")
