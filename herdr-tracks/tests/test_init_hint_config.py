import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401
import guided  # noqa: E402
import init  # noqa: E402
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


class InitCommandHintTest(WsCase):
    def setUp(self):
        super().setUp()
        self.cfg = os.path.join(self.tmp, "c.toml")
        with open(self.cfg, "w", encoding="utf-8") as f:
            f.write('[workspace]\ndefault_branch = "main"\n')
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_CONFIG", guided.AGENT_ENV)}
        p = mock.patch.dict(os.environ, env, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def call(self, main, *args):
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(["--ws", self.ws, "--home", self.home, *args])
        return rc, out.getvalue(), err.getvalue()

    def test_init_dry_run_answer_command_carries_the_config_file(self):
        _, out, _ = self.call(init.main, "--config", self.cfg, "--json")
        self.assertIn(f"init.py --ws {self.ws} --config {os.path.abspath(self.cfg)}", json.loads(out)["answer_with"])

    def test_init_pending_footer_carries_the_config_file(self):
        _, out, _ = self.call(init.main, "--config", self.cfg)
        self.assertIn(f"init.py --ws {self.ws} --config {os.path.abspath(self.cfg)}", out)

    def test_init_agent_flag_refusal_command_carries_the_config_file(self):
        os.environ[guided.AGENT_ENV] = "1"
        rc, _, err = self.call(init.main, "--config", self.cfg, "--apply", "--yes")
        self.assertEqual(rc, 2)
        self.assertIn(f"init.py --ws {self.ws} --config {os.path.abspath(self.cfg)}", err)

    def test_guided_answer_command_carries_the_config_file(self):
        _, out, _ = self.call(guided.main, "--config", self.cfg, "--json")
        self.assertIn(f"guided.py --ws {self.ws} --config {os.path.abspath(self.cfg)}", json.loads(out)["answer_with"])

    def test_without_config_the_init_commands_have_no_config_flag(self):
        _, out, _ = self.call(init.main, "--json")
        self.assertNotIn("--config", json.loads(out)["answer_with"])
        os.environ[guided.AGENT_ENV] = "1"
        _, _, err = self.call(init.main, "--apply", "--yes")
        self.assertNotIn("--config", err)


if __name__ == "__main__":
    unittest.main()
