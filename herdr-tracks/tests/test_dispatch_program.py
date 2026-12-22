import json
import subprocess
import unittest
from unittest import mock

import _paths
from init_helpers import fake_gh_login
from test_coordinator_cli import Env, cli
from test_lead import FakeHerdr


def setUpModule():
    fake_gh_login()


class DispatchProgramTest(Env):
    def dispatch_program(self, **kwargs):
        herdr = FakeHerdr()
        run = subprocess.run

        def fake(argv, **kw):
            if argv[0] == "herdr":
                return subprocess.CompletedProcess(argv, 0, json.dumps(herdr(*argv[1:])), "")
            return run(argv, **kw)

        with mock.patch("subprocess.run", fake):
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", self.tmp + "/p_ws", "--cwd", self.tmp,
                           "--state", self.state, "--workspace", "w2"], **kwargs)
        self.assertEqual(rc, 0, out)
        self.assertEqual(json.loads(out)["agent"], "i7-claude-lead")
        return herdr.calls

    def test_dispatch_runs_program_in_lead_pane_without_model(self):
        calls = self.dispatch_program()
        commands = [c[-1] for c in calls if c[:3] == ("pane", "run", "p1")]
        shell = "\n".join(commands)
        for token in ("gh auth token --user lead-acct", "HERDR_TRACKS_AGENT=1", "HERDR_TRACKS_ISSUE=7"):
            self.assertIn(token, shell)
        self.assertFalse(any(c[:2] == ("agent", "start") for c in calls))
        self.assertNotRegex(shell, r"\b(?:claude|codex)\s")
        self.assertEqual(shell.count("lead_run.py"), 1)
        for token in ("HERDR_TRACKS_CONFIG=" + self.cfg, "python3 -I", "--issue 7", "--slug demo"):
            self.assertIn(token, shell)
