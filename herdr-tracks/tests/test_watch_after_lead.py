import unittest
from pathlib import Path

import _paths
import expand
import test_coordinator_watch as watch
import test_lead_on_demand as demand


class WatchAfterLeadTest(unittest.TestCase):
    def test_watch_reports_again_once_the_lead_has_finished(self):
        case = watch.WatchTest()
        case.setUp()
        case.herdr.screens["i7-codex-builder"] = watch.APPROVAL
        case.herdr.statuses["i7-codex-builder"] = "blocked"
        expand.save_queue(case.state, {"issues": {7: {"status": "running"}}})
        lead = demand.LeadOnDemandTest()
        lead.screen = demand.JudgmentScreens(1)
        rc, result = lead.cli(case.ws)
        self.assertEqual((rc, lead.screen.events), (0, ["stop", "lead"]), result)
        box = str(Path(case.ws, "box"))
        self.assertEqual(case.poll(100, "--box", box), "")
        self.assertIn("#7 疑似卡住", case.poll(221, "--box", box))
