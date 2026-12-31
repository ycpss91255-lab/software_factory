import os
import signal
import tempfile
import unittest
from pathlib import Path

import _paths
import expand
import test_coordinator_watch as watch
import test_lead_on_demand as demand


class WatchLeadKilledTest(unittest.TestCase):
    def test_watch_reports_again_after_the_run_is_killed_while_lead_is_active(self):
        case = watch.WatchTest()
        case.setUp()
        case.herdr.screens["i7-codex-builder"] = watch.APPROVAL
        case.herdr.statuses["i7-codex-builder"] = "blocked"
        expand.save_queue(case.state, {"issues": {7: {"status": "running"}}})
        child = os.fork()
        if not child:
            try:
                tempfile.tempdir = case.ws
                lead = demand.LeadOnDemandTest()
                lead.screen = demand.JudgmentScreens(1)
                lead.screen.launch = lambda: os.kill(os.getpid(), signal.SIGKILL)
                lead.cli(case.ws)
            finally:
                os._exit(1)
        _, status = os.waitpid(child, 0)
        self.assertTrue(os.WIFSIGNALED(status), status)
        self.assertEqual(os.WTERMSIG(status), signal.SIGKILL)
        box = str(Path(case.ws, "box"))
        self.assertEqual(case.poll(100, "--box", box), "")
        self.assertIn("#7 疑似卡住", case.poll(221, "--box", box))
