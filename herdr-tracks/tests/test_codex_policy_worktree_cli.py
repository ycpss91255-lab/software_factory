import io
import json
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
import shlex
import subprocess
import sys
import unittest
from unittest import mock

import _paths
from fake_herdr import idle_pane
import herdr_drive as drive
from idle_screens import COMPOSER


class CodexPolicyWorktreeCliTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir())
        self.worktree = self.ws / "worktree" / "790" / "policy"
        self.worktree.mkdir(parents=True)
        (self.ws / "task.md").write_text("pending", encoding="utf-8")
        (self.ws / "schema.json").write_text("{}", encoding="utf-8")

    def launch(self, name):
        agent, typed = {}, []

        def herdr(argv, **kwargs):
            cmd, result = argv[1:], {}
            if cmd[:2] == ["agent", "get"]:
                if not agent:
                    return subprocess.CompletedProcess(argv, 1, "", "no such agent")
                result = {"agent": agent}
            elif cmd[:2] == ["agent", "list"]:
                result = {"agents": [agent] if agent else []}
            elif cmd[:2] == ["pane", "layout"]:
                result = {"layout": {"panes": [{"pane_id": "anchor", "rect": {"width": 80, "height": 30}}]}}
            elif cmd[:2] == ["pane", "process-info"]:
                result = idle_pane()["result"]
            elif cmd[:2] == ["pane", "split"]:
                result = {"pane": {"pane_id": "p1"}}
            elif cmd[:2] == ["pane", "run"]:
                typed.append(cmd[3])
            elif cmd[:2] == ["agent", "read"]:
                return subprocess.CompletedProcess(argv, 0, COMPOSER["codex"], "")
            elif cmd[:2] == ["agent", "start"]:
                agent.update(name=name, pane_id="p1", agent_status="working", kind="codex")
            elif cmd[:2] == ["agent", "read"]:
                return subprocess.CompletedProcess(argv, 0, "› ", "")
            return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")

        argv = ["herdr_drive.py", "--name", name, "--kind", "codex", "--split-in", "anchor",
                "--gh-user", "acct", "--repo", "org/project", "--cwd", str(self.ws), "--ws", str(self.ws),
                "--worktree", str(self.worktree), "--box", str(self.ws / ".box"),
                "--task-file", str(self.ws / "task.md"), "--schema-file", str(self.ws / "schema.json"),
                "--poll-s", "0"]
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(drive.bounded_run, "run", herdr), \
                redirect_stdout(out), redirect_stderr(err), self.assertRaises(SystemExit) as exit_info:
            drive.main()
        self.assertEqual(exit_info.exception.code, 5, out.getvalue() + err.getvalue())
        return next(cmd for cmd in typed if "HERDR_TRACKS_AGENT=" in cmd)

    def test_worktree_option_reaches_pane_and_keeps_working_directory(self):
        for name in ("sf-i790-tester", "sf-i790-review-spec-r2"):
            with self.subTest(name=name):
                exported, moved = self.launch(name).split("; cd ")
                self.assertIn(f"HERDR_TRACKS_WORKTREE={self.worktree}", shlex.split(exported))
                self.assertEqual(shlex.split(moved.split(";")[0]), [str(self.ws)])
