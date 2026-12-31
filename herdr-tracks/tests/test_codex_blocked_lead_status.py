import io
import unittest
from contextlib import redirect_stdout

import _paths
import coordinator
from init_helpers import state_file
from test_coordinator_refresh import FakeHerdr, forge, lead, table_running


class BlockedLeadStatusTest(unittest.TestCase):
    def test_status_shows_pending_lead_command(self):
        state = state_file(_paths.tmpdir())
        table_running().save(state)
        command = "example-tool inspect 842"
        screen = ("  Would you like to run the following command?\n\n"
                  f"  $ {command}\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n")
        run = FakeHerdr(agents=[lead("blocked")], read_out=screen)
        out = io.StringIO()
        with redirect_stdout(out):
            rc = coordinator.main(["status", "--state", state, "--refresh"],
                                  run=run, now=200, forge=forge(None))
        self.assertEqual(rc, 0)
        self.assertIn(command, out.getvalue())
