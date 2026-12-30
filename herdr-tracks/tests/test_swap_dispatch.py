from unittest.mock import patch

import _paths
import coordinator
from init_helpers import fake_gh_login
from test_coordinator_cli import Env, cli
from test_swap_admission import sample


def setUpModule():
    fake_gh_login()


class SwapDispatchTest(Env):
    def test_dispatch_blocks_low_swap_before_launch(self):
        with open(self.cfg, "a", encoding="utf-8") as config:
            config.write("[resources]\nswap_free_low_mb=937\n")
        with patch("resources.local_sample", return_value=sample(4096, 623)), \
                patch("lead.launch", return_value="i7-claude-lead") as launch:
            rc, output = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                              "--ws", self.tmp + "/p_ws", "--cwd", self.tmp, "--state", self.state])
        self.assertNotEqual(rc, 0, output)
        launch.assert_not_called()
        self.assertIn("623", output)
        self.assertIn("937", output)
        row = coordinator.StatusTable.load(self.state).rows.get(7, {})
        self.assertNotEqual(row.get("state"), "進行中")
