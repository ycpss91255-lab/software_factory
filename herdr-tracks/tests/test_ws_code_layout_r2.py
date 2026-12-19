from init_helpers import WsCase
import team_layout
import test_ws_code_layout as base

NAMES = {"lead": "sf-i680-lead", "reviewer-spec": "sf-i680-review-spec",
         "reviewer-standards": "sf-i680-review-standards", "reviewer-final": "sf-i680-review-final",
         "tester": "sf-i680-tester", "researcher": "sf-i680-research"}


class RoleLabelLayout(WsCase):
    run_herdr = base.LabelLayout.run_herdr

    def setUp(self):
        super().setUp()
        base.configure_code(self.ws, "sf")
        self.box = str(base.Path(self.ws, ".box"))
        self.herdr = base.FakeHerdr()
        self.labels = {}

    def ensure(self, role):
        return team_layout.ensure_slot("i680", role, self.box, research=role == "researcher",
                                       run=self.run_herdr)["pane_id"]

    def test_labels_use_agent_role_names(self):
        panes = {role: self.ensure(role) for role in NAMES}
        self.assertEqual(self.labels, {panes[role]: name for role, name in NAMES.items()})

    def test_rebalance_labels_pane_with_round_agent_name(self):
        self.ensure("lead")
        pane = self.ensure("reviewer-spec")
        self.herdr.add_agent("sf-i680-review-spec-r2", pane)
        self.labels[pane] = "sf-i680-review-spec"
        team_layout.rebalance("i680", self.box, run=self.run_herdr)
        self.assertEqual(self.labels[pane], "sf-i680-review-spec-r2")
