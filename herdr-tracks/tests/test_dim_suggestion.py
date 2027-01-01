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
from idle_screens import RULE


DIM = "\x1b[2m繼續處理下一個問題\x1b[0m"
PROMPT = ["agent", "prompt", "i7-claude-lead", "選 B"]
CLEAR = ["agent", "send-keys", "i7-claude-lead", "ctrl+u"]


def screen(argv, body):
    if "--format" not in argv or argv[argv.index("--format") + 1] != "ansi":
        body = re.sub(r"\x1b\[[0-9;]*m", "", body)
    return f"● 已完成。\n\n{RULE}\n❯ {body}\n{RULE}\n"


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

    def test_clear_draft_before_reply_when_suggestion_remains(self):
        for body in ("草稿", "草稿" + DIM, DIM + "草稿"):
            with self.subTest(body=body):
                result, inputs = self.forward(body)
                self.assertEqual(result, (0, "sent"))
                self.assertEqual(inputs, [CLEAR, PROMPT])

    def test_stuck_draft_blocks_reply(self):
        for body in ("草稿", "草稿" + DIM, DIM + "草稿"):
            with self.subTest(body=body):
                (code, message), inputs = self.forward(body, stuck=True)
                self.assertNotEqual(code, 0)
                self.assertIn("input_not_cleared", message)
                self.assertTrue(inputs)
                self.assertEqual(inputs, [CLEAR] * len(inputs))

    def test_existing_claude_accepts_task_with_suggestion(self):
        box = Path(_paths.tmpdir())
        task = box / "task.md"
        schema = box / "schema.json"
        task.write_text("task")
        schema.write_text('{"type":"object"}')
        argv = ["herdr_drive.py", "--name", "n", "--kind", "claude", "--use-pane", "p",
                "--cwd", str(box), "--box", str(box), "--task-file", str(task),
                "--schema-file", str(schema), "--poll-s", "0"]

        def herdr(args, **kwargs):
            output = ""
            if args[1:3] == ["agent", "get"]:
                output = json.dumps({"result": {"agent": {"agent_status": "idle", "pane_id": "p"}}})
            elif args[1:3] == ["agent", "read"]:
                output = screen(args, DIM)
            return subprocess.CompletedProcess(args, 0, output, "")

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(drive, "dispatched_worker", return_value=True), \
                mock.patch.object(drive.bounded_run, "run", side_effect=herdr), \
                mock.patch.object(drive.time, "sleep"), \
                redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            drive.main()
        data = json.loads(out.getvalue())
        self.assertEqual((exit_info.exception.code, data["status"]), (5, "running"), data)
