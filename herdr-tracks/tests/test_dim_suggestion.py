import io
import json
import re
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import coordinator
import herdr_drive as drive
from fake_herdr import idle_pane
from idle_screens import RULE


DIM = "\x1b[2m繼續處理下一個問題\x1b[0m"
NUMBERED = "\x1b[2m1. 繼續處理下一個問題\x1b[0m"
PROMPT = ["agent", "prompt", "i7-claude-lead", "選 B"]
CLEAR = ["agent", "send-keys", "i7-claude-lead", "ctrl+u"]


def screen(argv, body):
    rule = f"\x1b[0m\x1b[38;2;136;136;136m{RULE}"
    prompt = f"\x1b[0m\x1b[38;2;168;168;168m❯\u00a0\x1b[0m{body}"
    lines = ["● 已完成。", "", rule, prompt, rule]
    if "--ansi" in argv or "--format ansi" in " ".join(argv):
        return "\r\n".join(lines) + "\r\n"
    return "\n".join(re.sub(r"\x1b\[[0-9;]*m", "", line).rstrip() for line in lines) + "\n"


class DimSuggestionTest(unittest.TestCase):
    def forward(self, body, stuck=False):
        inputs = []

        def run(argv):
            nonlocal body
            if argv[:2] == ["agent", "read"]:
                return 0, screen(argv, body)
            inputs.append(argv)
            if argv == CLEAR and not stuck:
                body = DIM
            return 0, "sent"

        with mock.patch.object(drive.time, "sleep"):
            return coordinator.forward_reply(7, "選 B", run), inputs

    def test_suggestion_only_sends_exact_reply_once(self):
        result, inputs = self.forward(DIM)
        self.assertEqual(result, (0, "sent"))
        self.assertEqual(inputs, [PROMPT])

    def test_numbered_suggestion_sends_exact_reply_once(self):
        result, inputs = self.forward(NUMBERED)
        self.assertEqual(result, (0, "sent"))
        self.assertEqual(inputs, [PROMPT])

    def test_clear_draft_before_reply_when_suggestion_remains(self):
        for body in ("草稿", "草稿" + DIM, DIM + "草稿"):
            with self.subTest(body=body):
                result, inputs = self.forward(body)
                self.assertEqual(result, (0, "sent"))
                self.assertEqual(inputs, [CLEAR, PROMPT])

    def test_stuck_numbered_draft_after_suggestion_blocks_reply(self):
        (code, message), inputs = self.forward(DIM + "1. 草稿", stuck=True)
        self.assertFalse([cmd for cmd in inputs if cmd[:2] == ["agent", "prompt"]])
        self.assertIn(CLEAR, inputs)
        self.assertNotEqual(code, 0)
        self.assertIn("input_not_cleared", message)

    def test_stuck_draft_blocks_reply(self):
        for body in ("草稿", "草稿" + DIM, DIM + "草稿"):
            with self.subTest(body=body):
                (code, message), inputs = self.forward(body, stuck=True)
                self.assertNotEqual(code, 0)
                self.assertIn("input_not_cleared", message)
                self.assertTrue(inputs)
                self.assertEqual(inputs, [CLEAR] * len(inputs))

    def test_stuck_colored_or_second_line_draft_blocks_reply(self):
        for body in ("\x1b[38;2;2;2;2m草稿\x1b[0m", "\x1b[38;5;2m草稿\x1b[0m", DIM + "\r\n  草稿"):
            with self.subTest(body=body):
                (code, message), inputs = self.forward(body, stuck=True)
                self.assertNotEqual(code, 0)
                self.assertIn("input_not_cleared", message)
                self.assertTrue(inputs)
                self.assertEqual(inputs, [CLEAR] * len(inputs))


class ExistingClaudeTest(unittest.TestCase):
    def herdr(self, argv, **kwargs):
        cmd = argv[1:]
        self.calls.append(cmd)
        result = {}
        if cmd[:2] == ["agent", "get"]:
            if not self.agent:
                return subprocess.CompletedProcess(argv, 1, "", "no such agent")
            result = {"agent": self.agent}
        elif cmd[:2] == ["agent", "read"]:
            return subprocess.CompletedProcess(argv, 0, screen(cmd, self.body), "")
        elif cmd[:2] == ["agent", "start"]:
            self.agent = {"name": "n", "pane_id": "p", "agent_status": "idle"}
        elif cmd[:2] == ["pane", "process-info"]:
            if self.pid is None:
                result = idle_pane()["result"]
            else:
                result = {"process_info": {"foreground_processes": [{"pid": self.pid, "name": "claude"}]}}
        return subprocess.CompletedProcess(argv, 0, json.dumps({"result": result}), "")

    def drive(self, task):
        self.calls = []
        (self.box / "task.md").write_text(task)
        argv = ["herdr_drive.py", "--name", "n", "--kind", "claude", "--use-pane", "p",
                "--gh-user", "acct", "--cwd", str(self.box), "--box", str(self.box),
                "--task-file", str(self.box / "task.md"),
                "--schema-file", str(self.box / "schema.json"), "--poll-s", "0"]
        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(drive.bounded_run, "run", side_effect=self.herdr), \
                mock.patch.object(drive, "CLEAR_PAUSE_S", 0), \
                redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            drive.main()
        return exit_info.exception.code, json.loads(out.getvalue())

    def dispatch_to_existing(self, body):
        self.box = Path(_paths.tmpdir())
        (self.box / "schema.json").write_text('{"type":"object"}')
        self.agent = self.pid = None
        self.body = ""
        code, data = self.drive("第一份任務")
        self.assertEqual((code, data["status"]), (5, "running"), data)
        start = next(c for c in self.calls if c[:2] == ["agent", "start"])
        self.body = body
        with subprocess.Popen(["claude", "-c", "import sys; sys.stdin.read()", *start[start.index("--") + 1:]],
                              executable=sys.executable, stdin=subprocess.PIPE, cwd=self.box,
                              env={"GH_TOKEN": "dummy", "HERDR_TRACKS_AGENT": "1"}) as process:
            self.pid = process.pid
            code, data = self.drive("第二份任務")
        self.assertFalse([c for c in self.calls if c[:2] in (["agent", "start"], ["pane", "close"])])
        return code, data, [c for c in self.calls if c[:2] == ["agent", "prompt"]]

    def test_existing_claude_accepts_task_with_empty_input(self):
        code, data, prompts = self.dispatch_to_existing("")
        self.assertEqual((code, data["status"]), (5, "running"), data)
        self.assertEqual(len(prompts), 1)

    def test_existing_claude_accepts_task_with_suggestion(self):
        code, data, prompts = self.dispatch_to_existing(DIM)
        self.assertEqual((code, data["status"]), (5, "running"), data)
        self.assertEqual(len(prompts), 1)
        self.assertNotIn("繼續處理下一個問題", " ".join(prompts[0]))

    def test_existing_claude_accepts_task_with_numbered_suggestion(self):
        code, data, prompts = self.dispatch_to_existing(NUMBERED)
        self.assertEqual((code, data["status"]), (5, "running"), data)
        self.assertEqual(len(prompts), 1)
        self.assertNotIn("繼續處理下一個問題", " ".join(prompts[0]))

    def test_stuck_numbered_draft_after_suggestion_blocks_dispatch(self):
        code, data, prompts = self.dispatch_to_existing(DIM + "1. 草稿")
        self.assertEqual(len(prompts), 0)
        self.assertEqual((code, data["status"], data.get("reason")),
                         (3, "blocked", "input_not_cleared"), data)

    def test_existing_claude_with_stuck_draft_is_blocked(self):
        for body in ("草稿", "草稿" + DIM, DIM + "草稿"):
            with self.subTest(body=body):
                code, data, prompts = self.dispatch_to_existing(body)
                self.assertEqual((code, data["status"], data.get("reason")),
                                 (3, "blocked", "input_not_cleared"), data)
                self.assertEqual(prompts, [])
