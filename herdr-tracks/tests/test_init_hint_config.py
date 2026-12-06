import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401
from init_helpers import CHAIN_TOML, WsCase, fake_gh_env  # noqa: E402
from test_use_check_coordinator import Env as DispatchEnv  # noqa: E402
from test_use_check_lead_run import Env as LeadEnv  # noqa: E402

TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use", "use_check.py")


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class HintCarriesConfig:
    def assert_hint_has_config(self, hint, ws, cfg):
        cfg = os.path.abspath(cfg)
        self.assertIn(f"init.py --ws {ws} --config {cfg}", hint)
        self.assertIn(f"init_launch.py --ws {ws} --config {cfg} --herdr", hint)


class UseCheckCliHintTest(HintCarriesConfig, WsCase):
    def test_blocked_hint_commands_carry_the_config_file(self):
        d = _paths.tmpdir()
        cfg = os.path.join(d, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(CHAIN_TOML)
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws, "--config", cfg], capture_output=True, text=True,
                           env=fake_gh_env(d))
        self.assertEqual(p.returncode, 6, p.stdout)
        self.assert_hint_has_config(json.loads(p.stdout)["hint"], self.ws, cfg)

    def test_without_config_the_hint_has_no_config_flag(self):
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws], capture_output=True, text=True)
        self.assertEqual(p.returncode, 6, p.stdout)
        self.assertNotIn("--config", json.loads(p.stdout)["hint"])


class LeadRunHintTest(HintCarriesConfig, LeadEnv):
    def test_blocked_launch_hint_carries_the_config_file(self):
        rc, out, _ = self.run_main("--base", "main")
        self.assertEqual(rc, 6, out)
        self.assert_hint_has_config(json.loads(out.splitlines()[0])["hint"], self.ws, self.cfg)


class DispatchHintTest(HintCarriesConfig, DispatchEnv):
    def test_blocked_dispatch_hint_carries_the_config_file(self):
        rc, out, _ = self.dispatch()
        self.assertEqual(rc, 6, out)
        self.assert_hint_has_config(json.loads(out.splitlines()[0])["hint"], self.ws, self.cfg)


if __name__ == "__main__":
    unittest.main()
