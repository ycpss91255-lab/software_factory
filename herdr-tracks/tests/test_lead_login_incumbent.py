import json
import os
import subprocess
from pathlib import Path
from unittest.mock import patch

from test_lead_local_weekly import LocalCase
import roles


class LoginIncumbentTest(LocalCase):
    def setUp(self):
        super().setUp()
        self.claude(20)
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        policy["value"]["priority"] = dict(coding=["codex"])
        settings.write_text(json.dumps(policy))
        exe = self.bin / "codex"
        exe.write_text("#!/bin/sh\n")
        self.login_status(1)
        fallback = self.screen.run

        def run(argv, **kw):
            if argv[0] == str(exe):
                return subprocess.CompletedProcess(argv, self.login_code, "", "")
            return fallback(argv, **kw)

        self.screen.run = run
        answer = self.answer
        self.answer = lambda argv: (3, json.dumps(dict(status="blocked", reason="login_required")))
        self.polls = None
        self.assertEqual(self.dispatched(), [("builder", "codex")])
        self.answer = answer

    def dispatched(self):
        self.calls.clear()
        rc, result = self.cli(self.tmp)
        self.assertIn(rc, (0, 2, 3), result)
        return self.calls[:1]

    def login_status(self, code):
        self.login_code = code

    def wait(self, seconds):
        super().wait(seconds)
        if self.polls is not None and not self.calls:
            self.polls += 1
            self.assertLess(self.polls, 10, "現任 codex 已可登入，隊伍仍在等待")
            if self.polls == 2:
                self.login_status(0)

    def test_stopped_team_keeps_unknown_incumbent_after_login_returns(self):
        self.assertEqual(self.dispatched(), [])
        self.login_status(0)
        self.assertEqual(self.dispatched(), [("builder", "codex")])

    def test_waiting_team_keeps_unknown_incumbent_after_login_returns(self):
        self.calls.clear()
        self.polls = 0
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertEqual(rc, 0, result)
        self.assertGreaterEqual(self.polls, 2)
        self.assertEqual([kind for role, kind in self.calls if role == "builder"], ["codex"])

    def test_stopped_team_keeps_unknown_manual_choice_after_login_returns(self):
        args = ["switch", "--ws", str(self.root.parent), "--config", str(Path(self.tmp, "c.toml")),
                "--reason", "指定寫程式", "--quota", json.dumps(dict(codex=90)),
                "--changes", json.dumps(dict(coding="codex"))]
        with patch.dict(os.environ, HERDR_TRACKS_ROLE="coordinator"):
            self.assertEqual(roles.main(args), 0)
        self.assertEqual(self.dispatched(), [])
        self.login_status(0)
        self.assertEqual(self.dispatched(), [("builder", "codex")])
