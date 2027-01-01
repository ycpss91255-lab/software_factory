import json
from pathlib import Path
import unittest

import _paths  # noqa: F401
import fake_herdr
import team_layout
import test_coordinator_watch
from test_coordinator_stuck import running
from test_ws_code_names import configure_code


class WatchUnrecorded(unittest.TestCase):
    poll = test_coordinator_watch.WatchTest.poll

    def setUp(self):
        self.ws = _paths.tmpdir()
        configure_code(self.ws, "sf")
        self.state = str(Path(self.ws, "state.json"))
        running().save(self.state)
        self.report = {"kind": "done"}
        self.herdr = fake_herdr.FakeHerdr()
        self.tab, lead = self.herdr.add_tab("i7")
        self.herdr.add_agent("sf-i7-lead", lead)
        table = team_layout.new_table(7, self.tab, "w1", None, False, 0.5)
        table["slots"]["lead"] = lead
        team_layout.save_table(Path(self.ws, ".box"), 7, table)
        _, out = self.herdr(["pane", "split", "--pane", lead, "--direction", "right", "--ratio", "0.5"])
        self.pane = json.loads(out)["result"]["pane"]["pane_id"]

    def test_done_closes_unrecorded_tester_and_tab(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        notice = self.poll(100)
        self.assertNotIn(self.tab, self.herdr.tabs, notice)
        self.assertEqual(self.herdr.agents, [])

    def test_unknown_pane_survives_and_is_reported(self):
        notice = self.poll(100)
        self.assertIn(self.pane, self.herdr.rects(self.tab)[0])
        self.assertNotIn("殘留：無", notice)
        self.assertIn(self.pane, notice)

    def test_failed_close_reports_unrecorded_tester(self):
        self.herdr.add_agent("sf-i7-tester-r15", self.pane)
        self.herdr.fail.update({"pane close", "tab close"})
        notice = self.poll(100)
        self.assertRegex(notice, rf"殘留.*({self.pane}|sf-i7-tester-r15)")
