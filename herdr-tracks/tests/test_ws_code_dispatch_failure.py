import json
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


class DispatchFailureWithCode(DispatchCase):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.dict(os.environ, HERDR_PANE_ID=""))
        configure_code(self.ws, "sf")
        self.configure("project")
        self.box = str(Path(self.ws, ".box"))
        self.herdr = FakeHerdr()

    def split(self, pane, direction):
        _, out = self.herdr(["pane", "split", "--pane", pane, "--direction", direction])
        return json.loads(out)["result"]["pane"]["pane_id"]

    def register(self, tab, slots):
        table = team_layout.new_table(7, tab, "w7", None, False, 0.5)
        table.update(slots=dict(slots), column=[role for role in slots if role != "lead"])
        team_layout.save_table(self.box, 7, table)

    def fail_dispatch(self, launcher):
        rc = coordinator.main(["dispatch", *self.args, "--state", str(Path(self.tmp, "state.json"))],
                              run=self.herdr, launcher=launcher, now=100)
        self.assertEqual(rc, 5, self.out.getvalue() + self.err.getvalue())
        return json.loads(self.out.getvalue().splitlines()[0])

    def existing_team_without_lead(self):
        tab, lead = self.herdr.add_tab("i7")
        builder = self.split(lead, "right")
        reviewer = self.split(lead, "down")
        self.herdr.kill_pane(lead)
        self.herdr.add_agent("sf-i7-builder", builder)
        self.herdr.add_agent("sf-i7-review-spec", reviewer)
        for agent in self.herdr.agents:
            agent["workspace_id"] = "w7"
        slots = {"lead": lead, "builder": builder, "reviewer-spec": reviewer}
        self.register(tab, slots)
        return tab, slots

    def test_existing_team_tab_is_preserved(self):
        tab, slots = self.existing_team_without_lead()

        def launcher(*args, **kwargs):
            raise RuntimeError("cannot restore lead")

        result = self.fail_dispatch(launcher)
        self.assertIn("cannot restore lead", result["error"])
        self.assertEqual(result["closed"], [])
        self.assertIn(tab, self.herdr.tabs)
        self.assertCountEqual(self.herdr.rects(tab)[0], [slots["builder"], slots["reviewer-spec"]])

    def test_only_restored_lead_is_closed_in_existing_team_tab(self):
        tab, slots = self.existing_team_without_lead()
        restored = []

        def launcher(*args, **kwargs):
            restored.append(self.split(slots["reviewer-spec"], "down"))
            self.register(tab, {**slots, "lead": restored[0]})
            raise RuntimeError("cannot start lead")

        result = self.fail_dispatch(launcher)
        self.assertEqual(result["closed"], [f"pane {restored[0]}"])
        self.assertCountEqual(self.herdr.rects(tab)[0], [slots["builder"], slots["reviewer-spec"]])

    def test_new_tab_is_closed(self):
        created = []

        def launcher(*args, **kwargs):
            tab, lead = self.herdr.add_tab("i7")
            created.append(tab)
            self.register(tab, {"lead": lead})
            raise RuntimeError("cannot start lead")

        result = self.fail_dispatch(launcher)
        self.assertEqual(result["closed"], [f"tab {created[0]}"])
        self.assertEqual(self.herdr.tabs, {})
