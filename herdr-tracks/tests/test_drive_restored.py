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
from idle_screens import COMPOSER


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
        elif key == ["agent", "read"]:
            return subprocess.CompletedProcess(argv, 0, COMPOSER[self.kind], "")
        elif key == ["pane", "layout"]:
            result = {"layout": {"panes": [{"pane_id": "anchor", "rect": {"width": 80, "height": 30}}]}}
        elif key == ["pane", "split"]:
            self.splits += 1
            result = {"pane": {"pane_id": f"p{self.splits}"}}
        elif key == ["agent", "start"]:
            self.agent = {"name": cmd[2], "pane_id": cmd[cmd.index("--pane") + 1],
                          "agent_status": "working", "kind": self.kind}
        elif key == ["pane", "process-info"] and not self.agent:
            result = {"process_info": {"pane_id": cmd[cmd.index("--pane") + 1], "shell_pid": 1,
                                       "foreground_process_group_id": 1,
                                       "foreground_processes": [{"pid": 1, "name": "fish"}]}}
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

    def check_empty_read(self, empty_file, outcome):
        self.kind = "claude"
        _, start, prompt = self.poll()
        flags = start[start.index("--") + 1:]
        author = b"worker"
        if outcome == "different":
            if empty_file == "cmdline":
                flags[-1] += "-changed"
            else:
                author = b"other"
        self.pid = 12345
        root = Path("/proc") / str(self.pid)
        data = {
            root / "cmdline": "\0".join([self.kind, *flags, ""]).encode(),
            root / "environ": (b"GH_TOKEN=dummy\0HERDR_TRACKS_AGENT=1\0GIT_AUTHOR_NAME=" + author + b"\0"
                               b"GIT_AUTHOR_EMAIL=worker@example.invalid\0GIT_COMMITTER_NAME=worker\0"
                               b"GIT_COMMITTER_EMAIL=worker@example.invalid\0"),
        }
        original = Path.read_bytes
        reads = 0

        def read(path):
            nonlocal reads
            if path == root / empty_file:
                reads += 1
                if reads > 1000:
                    self.fail("空內容重讀未停止")
                if reads == 1 or outcome == "empty":
                    return b""
            return data[path] if path in data else original(path)

        with mock.patch.object(Path, "read_bytes", read):
            actions = self.poll()
        if outcome == "match":
            self.assertEqual([c[:2] for c in self.calls if c[:2] in
                              (["pane", "close"], ["pane", "split"], ["agent", "start"])], [])
        else:
            self.assertEqual([c[:2] for c in actions], [["pane", "close"], ["pane", "run"],
                                                       ["agent", "start"], ["agent", "prompt"]])
            self.assertEqual(actions[0][-1], "p1")
            self.assertEqual(actions[2], ["p2" if arg == "p1" else arg for arg in start])
            self.assertEqual(actions[3], prompt)

    def test_empty_cmdline_then_match_keeps_worker(self):
        self.check_empty_read("cmdline", "match")

    def test_empty_environ_then_match_keeps_worker(self):
        self.check_empty_read("environ", "match")

    def test_empty_cmdline_then_different_flags_restarts_worker(self):
        self.check_empty_read("cmdline", "different")

    def test_empty_environ_then_different_identity_restarts_worker(self):
        self.check_empty_read("environ", "different")

    def test_persistently_empty_cmdline_restarts_worker(self):
        self.check_empty_read("cmdline", "empty")

    def test_persistently_empty_environ_restarts_worker(self):
        self.check_empty_read("environ", "empty")

    def test_codex_resume_restarts_and_resends(self):
        self.check_recovery("codex", "resume")

    def test_claude_resume_restarts_and_resends(self):
        self.check_recovery("claude", "--resume")

    def test_unavailable_process_info_restarts_and_resends(self):
        self.check_recovery("codex", None)
