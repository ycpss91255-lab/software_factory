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
import use_check  # noqa: E402
from init_helpers import CHAIN_CFG, CHAIN_TOML, WsCase, complete_marker, fake_gh_env  # noqa: E402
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


class TTY(io.StringIO):
    def isatty(self):
        return True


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

    def call_tty(self, main, *args):
        out, err = TTY(), io.StringIO()
        with mock.patch.object(sys, "stdin", TTY()), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = main(["--ws", self.ws, "--home", self.home, *args])
        return rc, err.getvalue()

    def test_interactive_refusal_in_an_agent_environment_carries_the_config_file(self):
        os.environ[guided.AGENT_ENV] = "1"
        for main, tool in ((init.main, "init.py"), (guided.main, "guided.py")):
            with self.subTest(tool=tool):
                rc, err = self.call_tty(main, "--config", self.cfg)
                self.assertEqual(rc, 2, err)
                self.assertIn(f"{tool} --ws {self.ws} --config {os.path.abspath(self.cfg)}", err)

    def test_without_config_the_init_commands_have_no_config_flag(self):
        _, out, _ = self.call(init.main, "--json")
        self.assertNotIn("--config", json.loads(out)["answer_with"])
        os.environ[guided.AGENT_ENV] = "1"
        _, _, err = self.call(init.main, "--apply", "--yes")
        self.assertNotIn("--config", err)


def chain_cfg(drop=(), **override):
    accts = {k: v for k, v in dict(CHAIN_CFG["forge"]["accounts"], **override).items() if k not in drop}
    return {"forge": {"accounts": accts}}


class AccountHintTest(WsCase):
    def gate(self, cfg, **kw):
        return use_check.gate(self.ws, cfg, err=io.StringIO(), home=_paths.tmpdir(), env={}, **kw)

    def assert_not_pointing_to_init(self, res):
        payload = use_check.blocked_payload(res)
        for text in (payload["hint"], payload["error"]):
            self.assertNotIn("tdd-workflow-init", text)
            self.assertNotIn("init.py", text)
            self.assertNotIn("init is not finished", text)

    def test_missing_accounts_hint_names_the_keys_to_add(self):
        complete_marker(self.ws)
        rc, res = self.gate(chain_cfg(drop=("test_writer", "final_reviewer")), config="/cfg/c.toml")
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
        hint = use_check.blocked_payload(res)["hint"]
        self.assertIn("[forge.accounts]", hint)
        self.assertIn("test_writer", hint)
        self.assertIn("final_reviewer", hint)
        self.assertNotIn("acceptance", hint)
        self.assertIn("/cfg/c.toml", hint)
        self.assert_not_pointing_to_init(res)

    def test_outdated_warn_and_missing_accounts_hint_covers_both(self):
        complete_marker(self.ws, skill_version="0.0.1")
        cfg = {"init": {"outdated": "warn"}, **chain_cfg(drop=("acceptance",))}
        rc, res = self.gate(cfg)
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
        self.assertTrue(res["outdated"])
        self.assertIn("[forge.accounts]", res["hint"])
        self.assertIn("init.py --ws " + self.ws, res["hint"])

    def test_shared_or_logged_out_accounts_do_not_point_to_init(self):
        complete_marker(self.ws)
        for cfg, logged_in in ((chain_cfg(acceptance="bld"), None), (chain_cfg(), lambda acct, host: acct != "fin")):
            with self.subTest(cfg=cfg):
                rc, res = self.gate(cfg, logged_in=logged_in)
                self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
                self.assertIn("[forge.accounts]", use_check.blocked_payload(res)["hint"])
                self.assert_not_pointing_to_init(res)

    def test_init_incomplete_and_missing_accounts_hint_covers_both(self):
        rc, res = self.gate(chain_cfg(drop=("acceptance",)))
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
        hint = use_check.blocked_payload(res)["hint"]
        self.assertIn("init.py --ws " + self.ws, hint)
        self.assertIn("[forge.accounts]", hint)
        self.assertIn("acceptance", hint)


if __name__ == "__main__":
    unittest.main()
