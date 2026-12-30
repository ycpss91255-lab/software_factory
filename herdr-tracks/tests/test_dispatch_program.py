import fcntl
import json
from pathlib import Path
import subprocess
import unittest
from unittest import mock

import _paths
from init_helpers import fake_gh_login
from test_coordinator_cli import Env, cli
from test_lead import FakeHerdr
from test_swap_admission import sample


def setUpModule():
    fake_gh_login()


class DispatchProgramTest(Env):
    def dispatch_program(self, *extra, **kwargs):
        herdr = FakeHerdr()
        run = subprocess.run

        def fake(argv, **kw):
            if argv[0] == "herdr":
                return subprocess.CompletedProcess(argv, 0, json.dumps(herdr(*argv[1:])), "")
            return run(argv, **kw)

        with mock.patch("subprocess.run", fake), mock.patch("resources.local_sample", return_value=sample(0, 0)):
            rc, out = cli(["dispatch", "--config", self.cfg, "--issue", "7", "--slug", "demo",
                           "--ws", self.tmp + "/p_ws", "--cwd", self.tmp,
                           "--state", self.state, "--workspace", "w2", *extra], **kwargs)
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

    def test_refresh_checks_live_lock_without_creating_or_releasing_it(self):
        for case in ("held", "released", "missing", "legacy"):
            with self.subTest(case=case):
                calls = self.dispatch_program()
                self.assertTrue(any("lead_run.py" in c[-1] for c in calls if c[:2] == ("pane", "run")))
                lock = Path(self.tmp, "p_ws", ".box", "lead-7.lock")
                agents = []
                lock.unlink(missing_ok=True)
                if case == "held":
                    owner = self.enterContext(lock.open("w"))
                    fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                elif case == "released":
                    lock.touch()
                else:
                    if case == "legacy":
                        agents.append(dict(name="i7-claude-lead", agent_status="working"))

                def run(argv):
                    return 0, json.dumps({"result": {"agents": agents}})

                rc, out = cli(["status", "--refresh", "--state", self.state, "--ws", self.tmp + "/p_ws"],
                              run=run, forge=lambda *a, **kw: {"kind": None})
                self.assertEqual(rc, 0, out)
                if case == "held":
                    with lock.open() as probe, self.assertRaises(BlockingIOError):
                        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    owner.close()
                self.assertEqual(lock.exists(), case in ("held", "released"))
                self.assertIn("進行中" if case in ("held", "legacy") else "疑似異常", out)
