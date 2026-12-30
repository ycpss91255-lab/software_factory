import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as drive
from test_no_prompt_suggestion import box_screen


class RestoredWorkerTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        (self.root / ".claude").mkdir()
        (self.root / ".claude/settings.json").write_text("{}")
        (self.root / "task.md").write_text("pending")
        (self.root / "schema.json").write_text("{}")
        self.calls = []
        self.agent = None
        self.splits = 0
        self.pid = None

    def herdr(self, argv, **kwargs):
        self.assertEqual(argv[0], "herdr")
        cmd = argv[1:]
        self.calls.append(cmd)
        key = cmd[:2]
        result = {}
        if key == ["agent", "get"]:
            if not self.agent:
                return subprocess.CompletedProcess(argv, 1, "", "no such agent")
            result = {"agent": self.agent}
        elif key == ["agent", "list"]:
            result = {"agents": [self.agent] if self.agent else []}
        elif key == ["pane", "layout"]:
            result = {"layout": {"panes": [{"pane_id": "anchor", "rect": {"width": 80, "height": 30}}]}}
        elif key == ["pane", "split"]:
            self.splits += 1
            result = {"pane": {"pane_id": f"p{self.splits}"}}
        elif key == ["agent", "start"]:
            self.agent = {"name": cmd[2], "pane_id": cmd[cmd.index("--pane") + 1],
                          "agent_status": "working", "kind": self.kind}
        elif key == ["agent", "read"]:
            return subprocess.CompletedProcess(argv, 0, "› " if self.kind == "codex" else box_screen(), "")
        elif key == ["pane", "process-info"]:
            self.assertEqual(cmd[cmd.index("--pane") + 1], self.agent["pane_id"])
            if self.pid is None:
                return subprocess.CompletedProcess(argv, 1, "", "process info unavailable")
            result = {"process_info": {"pane_id": self.agent["pane_id"], "shell_pid": 1,
                                       "foreground_process_group_id": self.pid,
                                       "foreground_processes": [{"pid": self.pid, "name": self.kind,
                                                                 "cwd": str(self.root)}]}}
        elif key == ["pane", "close"]:
            self.assertEqual(cmd[-1], self.agent["pane_id"])
            self.agent = None
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")

    def poll(self):
        self.calls.clear()
        argv = ["herdr_drive.py", "--name", "worker", "--kind", self.kind, "--split-in", "anchor",
                "--gh-user", "acct", "--git-name", "worker", "--git-email", "worker@example.invalid",
                "--cwd", str(self.root), "--ws", str(self.root), "--box", str(self.root / "box"),
                "--task-file", str(self.root / "task.md"), "--schema-file", str(self.root / "schema.json"),
                "--poll-s", "0"]
        with mock.patch.object(sys, "argv", argv), mock.patch.object(drive.bounded_run, "run", self.herdr), \
                redirect_stdout(io.StringIO()), self.assertRaises(SystemExit) as exit_info:
            drive.main()
        self.assertEqual(exit_info.exception.code, 5)
        return [c for c in self.calls if c[:2] in (["pane", "close"], ["pane", "run"],
                                                  ["agent", "start"], ["agent", "prompt"])]

    def poll_with_process(self, args, env):
        with subprocess.Popen([self.kind, "-c", "import sys; sys.stdin.read()", *args],
                              executable=sys.executable, stdin=subprocess.PIPE, cwd=self.root,
                              start_new_session=True, env=env) as process:
            self.pid = process.pid
            return self.poll()

    def check_recovery(self, kind, resume):
        self.kind = kind
        _, start, prompt = self.poll()
        flags = start[start.index("--") + 1:]
        if kind == "codex":
            self.assertEqual(flags[:5], ["-s", "workspace-write", "-a", "on-request", "--no-daemon"])
            self.assertIn("check_for_update_on_startup=false", flags)
        else:
            self.assertEqual(flags[:4], ["--permission-mode", "auto", "--disallowedTools", "SendMessage"])
            self.assertIn("--settings", flags)
        env = {"GH_TOKEN": "dummy", "HERDR_TRACKS_AGENT": "1", "GIT_AUTHOR_NAME": "worker",
               "GIT_AUTHOR_EMAIL": "worker@example.invalid", "GIT_COMMITTER_NAME": "worker",
               "GIT_COMMITTER_EMAIL": "worker@example.invalid"}
        self.assertEqual(self.poll_with_process(flags, env), [])
        self.pid = None
        actions = self.poll() if resume is None else self.poll_with_process([resume, "session"], {})
        self.assertEqual([c[:2] for c in actions], [["pane", "close"], ["pane", "run"],
                                                  ["agent", "start"], ["agent", "prompt"]])
        close, new_init, restart, resend = actions
        self.assertEqual(close[-1], "p1")
        self.assertEqual(new_init[:3], ["pane", "run", "p2"])
        for setting in ("GH_TOKEN=$(gh auth token --user acct)", "HERDR_TRACKS_AGENT=1",
                        "GIT_AUTHOR_NAME=worker", "GIT_AUTHOR_EMAIL=worker@example.invalid"):
            self.assertIn(setting, new_init[3])
        self.assertEqual(restart, ["p2" if arg == "p1" else arg for arg in start])
        self.assertEqual(resend, prompt)

    def test_codex_resume_restarts_and_resends(self):
        self.check_recovery("codex", "resume")

    def test_claude_resume_restarts_and_resends(self):
        self.check_recovery("claude", "--resume")

    def test_unavailable_process_info_restarts_and_resends(self):
        self.check_recovery("codex", None)
