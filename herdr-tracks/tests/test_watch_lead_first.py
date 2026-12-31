import unittest
from pathlib import Path

import _paths
import expand
import test_coordinator_watch as watch
import test_lead_on_demand as demand


class WatchLeadFirstTest(unittest.TestCase):
    def test_watch_suppresses_inactive_and_lead_handled_teams(self):
        for status in ("queued", "paused", "lead", "running"):
            with self.subTest(status=status):
                case = watch.WatchTest()
                case.setUp()
                case.herdr.screens["i7-codex-builder"] = watch.APPROVAL
                case.herdr.statuses["i7-codex-builder"] = "blocked"
                entry = {"status": "queued" if status == "queued" else "running"}
                if status == "paused":
                    entry["pause"] = {"reason": "等待確認"}
                expand.save_queue(case.state, {"issues": {7: entry}})
                output = []

                def poll():
                    output.extend(case.poll(t, "--box", str(Path(case.ws, "box"))) for t in (100, 221))
                    return 1

                if status == "lead":
                    lead = demand.LeadOnDemandTest()
                    lead.screen = demand.JudgmentScreens(1)
                    lead.screen.launch = poll
                    lead.cli(case.ws)
                else:
                    poll()
                if status == "running":
                    self.assertIn("#7 疑似卡住", output[-1])
                else:
                    self.assertEqual(output, ["", ""])
