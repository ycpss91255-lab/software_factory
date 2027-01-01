import fcntl
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import coordinator
from test_coordinator_cli import Env, cli, setUpModule  # noqa: F401


class RunningLead(Env):
    def test_dispatch_keeps_locked_lead_running(self):
        ws = Path(self.tmp, "p_ws")
        box = ws / ".box"
        box.mkdir(exist_ok=True)
        table = coordinator.StatusTable()
        table.dispatched(7, 1)
        table.save(self.state)
        launch = mock.Mock(return_value="i7-claude-lead")
        run = mock.Mock(return_value=(0, "{}"))
        with (box / "lead-7.lock").open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", str(ws), "--cwd", self.tmp, "--state", self.state],
                          launcher=launch, run=run, now=5)
        self.assertEqual(rc, 0, out)
        launch.assert_not_called()
        for call in run.call_args_list:
            self.assertTrue({"run", "send", "close", "start"}.isdisjoint(call.args[0]), call)
        self.assertIn("已在執行", out)
        self.assertNotIn("blocked", out)
        self.assertEqual(coordinator.StatusTable.load(self.state).rows[7]["state"], "進行中")
