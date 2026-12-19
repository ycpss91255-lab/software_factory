from pathlib import Path

from init_helpers import WsCase
from fake_herdr import FakeHerdr
from test_ws_code_names import configure_code
import team_layout
import test_ws_code_layout


class RecordedTabRebalance(WsCase):
    run_herdr = test_ws_code_layout.LabelLayout.run_herdr
    ensure = test_ws_code_layout.LabelLayout.ensure

    def setUp(self):
        super().setUp()
        configure_code(self.ws, "sf")
        self.box = str(Path(self.ws, ".box"))
        self.herdr = FakeHerdr()
        self.labels = {}

    def test_rebalance_repairs_recorded_tab_despite_earlier_similar_agent(self):
        _, outside = self.herdr.add_tab("i680")
        lead = self.ensure("lead")
        builder = self.ensure("builder")
        self.herdr.add_agent("sf-i680-research", outside)
        self.labels[builder] = "changed"
        team_layout.rebalance("i680", self.box, run=self.run_herdr)
        self.assertEqual(self.labels, {lead: "sf-i680-lead", builder: "sf-i680-builder"})
