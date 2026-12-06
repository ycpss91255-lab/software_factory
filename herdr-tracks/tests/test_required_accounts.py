import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

import _paths  # noqa: F401
import lead_run  # noqa: E402
import use_check  # noqa: E402
from init_helpers import CHAIN_CFG, CHAIN_TOML, WsCase, complete_marker, fake_gh_env  # noqa: E402
from test_use_check_coordinator import Env as DispatchEnv  # noqa: E402
from test_use_check_lead_run import Env as LeadEnv  # noqa: E402

ROLES = '[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
ACCOUNTS = {"admin": "adm", "lead": "lead-acct", "builder": "bld", "test_writer": "tw", "acceptance": "acc",
            "final_reviewer": "fin", "reviewer": "rev"}


def config_text(drop=(), **override):
    accts = {k: v for k, v in dict(ACCOUNTS, **override).items() if k not in drop}
    return (ROLES + '[workspace]\ndefault_branch="main"\n[forge]\nrepo="o/r"\n[forge.accounts]\n'
            + "".join(f'{k}="{v}"\n' for k, v in accts.items()))


def dry_run(text):
    tmp = _paths.tmpdir()
    ws = os.path.join(tmp, "p_ws")
    p = os.path.join(tmp, "c.toml")
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)
    complete_marker(ws)
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", ws, "--cwd", tmp, "--dry-run"])
    return rc, json.loads(out.getvalue().splitlines()[0])


class LeadRunFinalReviewerTest(unittest.TestCase):
    def test_missing_final_reviewer_refuses_even_a_dry_run(self):
        rc, res = dry_run(config_text(drop=("final_reviewer",)))
        self.assertEqual(rc, 1, res)
        self.assertNotIn("steps", res)
        self.assertIn("[forge.accounts] final_reviewer", res["error"])
        self.assertIn("#432", res["error"])

    def test_missing_final_reviewer_never_falls_back_to_one_review_stage(self):
        rc, res = dry_run(config_text(drop=("final_reviewer",)))
        self.assertNotIn("two_stage_review", res)
        self.assertNotEqual(rc, 0)

    def test_with_final_reviewer_the_plan_has_two_review_stages(self):
        rc, res = dry_run(config_text())
        self.assertEqual(rc, 0, res)
        self.assertTrue(res["two_stage_review"])


def chain_cfg(drop=(), **override):
    accts = {k: v for k, v in dict(CHAIN_CFG["forge"]["accounts"], **override).items() if k not in drop}
    return {"forge": {"accounts": accts}}


class UseCheckAccountsTest(WsCase):
    def setUp(self):
        super().setUp()
        complete_marker(self.ws)

    def gate(self, cfg, **kw):
        return use_check.gate(self.ws, cfg, err=io.StringIO(), home=_paths.tmpdir(), env={}, **kw)

    def test_complete_chain_accounts_pass(self):
        rc, res = self.gate(chain_cfg())
        self.assertIsNone(rc, res["problems"])

    def test_each_missing_chain_account_blocks_and_is_named(self):
        for role in ("test_writer", "acceptance", "final_reviewer"):
            with self.subTest(role=role):
                rc, res = self.gate(chain_cfg(drop=(role,)))
                self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
                self.assertTrue(any(role in p for p in res["problems"]), res["problems"])
                self.assertIn(role, use_check.blocked_payload(res)["error"])

    def test_all_missing_chain_accounts_are_listed_together(self):
        rc, res = self.gate({})
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
        text = " ".join(res["problems"])
        for role in ("test_writer", "acceptance", "final_reviewer"):
            self.assertIn(role, text)

    def test_preflight_never_passes_without_test_writer(self):
        rc, _ = self.gate(chain_cfg(drop=("test_writer",)))
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)

    def test_opposed_roles_sharing_an_account_block(self):
        for override, pair in (({"acceptance": "bld"}, ("builder", "acceptance")),
                               ({"test_writer": "BLD"}, ("builder", "test_writer")),
                               ({"final_reviewer": "lead-acct"}, ("lead", "final_reviewer"))):
            with self.subTest(override=override):
                rc, res = self.gate(chain_cfg(**override))
                self.assertEqual(rc, use_check.USE_BLOCKED_EXIT)
                self.assertTrue(any(all(r in p for r in pair) for p in res["problems"]), res["problems"])


NOT_FIN = ('#!/bin/sh\nif [ -n "$GH_TOKEN$GITHUB_TOKEN" ]; then echo env-token; exit 0; fi\n'
           'if [ "$1 $2" != "auth token" ]; then exit 1; fi\n'
           'if [ "$4" = "fin" ]; then echo "no oauth token found" >&2; exit 1; fi\necho fake-token\n')
ONLY_GHE = ('#!/bin/sh\nif [ "$1 $2 $5 $6" = "auth token --hostname ghe.example" ]; then echo fake-token; exit 0; fi\n'
            'exit 1\n')
TOOL = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "use", "use_check.py")


class UseCheckLoginTest(WsCase):
    def setUp(self):
        super().setUp()
        complete_marker(self.ws)

    def run_cli(self, extra_env=None, script=NOT_FIN, forge=""):
        d = _paths.tmpdir()
        cfg = os.path.join(d, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(forge + CHAIN_TOML)
        env = dict(fake_gh_env(d, script), **(extra_env or {}))
        p = subprocess.run([sys.executable, "-I", TOOL, "--ws", self.ws, "--config", cfg], capture_output=True, text=True,
                           env=env)
        return p.returncode, json.loads(p.stdout)

    def test_cli_blocks_when_an_account_is_not_logged_in(self):
        rc, res = self.run_cli()
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, res)
        self.assertTrue(any("fin" in p and "final_reviewer" in p for p in res["problems"]), res["problems"])

    def test_cli_probe_ignores_a_token_in_the_environment(self):
        rc, res = self.run_cli({"GH_TOKEN": "x", "GITHUB_TOKEN": "y"})
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, res)

    def test_cli_probes_the_configured_forge_host(self):
        rc, res = self.run_cli(script=ONLY_GHE, forge='[forge]\nhost = "ghe.example"\n')
        self.assertEqual(rc, 0, res)
        rc, res = self.run_cli(script=ONLY_GHE)
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, res)
        self.assertTrue(any("github.com" in p for p in res["problems"]), res["problems"])


class LoginProbe:
    def setUp(self):
        super().setUp()
        complete_marker(self.ws)
        self.probed = []

        def logged_in(acct, host):
            self.probed.append(acct)
            return acct != "fin"
        p = mock.patch.object(use_check, "gh_logged_in", logged_in)
        p.start()
        self.addCleanup(p.stop)

    def assert_blocked_on_fin(self, rc, out):
        self.assertEqual(rc, use_check.USE_BLOCKED_EXIT, out)
        res = json.loads(out.splitlines()[0])
        self.assertTrue(any("fin" in p and "final_reviewer" in p for p in res["problems"]), res["problems"])
        self.assertIn("fin", self.probed)


class LeadRunLoginTest(LoginProbe, LeadEnv):
    def test_launch_with_an_account_not_logged_in_is_blocked_before_anything_starts(self):
        rc, out, _ = self.run_main("--base", "main")
        self.assert_blocked_on_fin(rc, out)
        self.started.assert_not_called()
        self.io.assert_not_called()

    def test_dry_run_does_not_probe_gh(self):
        rc, out, _ = self.run_main("--dry-run")
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.probed, [])


class DispatchLoginTest(LoginProbe, DispatchEnv):
    def test_dispatch_with_an_account_not_logged_in_is_blocked_before_any_launch(self):
        rc, out, _ = self.dispatch()
        self.assert_blocked_on_fin(rc, out)
        self.launcher.assert_not_called()
        self.assertEqual(self.herdr_calls, [])


if __name__ == "__main__":
    unittest.main()
