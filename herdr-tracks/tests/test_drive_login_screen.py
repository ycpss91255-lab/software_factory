import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as drive

LOGIN = {
    "claude": "Select login method:\n❯ 1. Claude account with subscription\n  2. Anthropic Console account",
    "codex": "Welcome to Codex [v1]\n› 1. Sign in with ChatGPT\n  2. Sign in with Device Code\n  3. Provide your own API key",
    "agy": "Sign in to your account\n  Log in with your Google account\n  Sign in with SSO",
}


class LoginScreenTest(unittest.TestCase):
    def drive(self, kind, *frames, finish=False):
        box = Path(_paths.tmpdir())
        task = box / "task.md"
        schema = box / "schema.json"
        task.write_text("task")
        schema.write_text('{"type":"object"}')
        argv = ["herdr_drive.py", "--name", "n", "--kind", kind, "--use-pane", "p",
                "--gh-user", "u", "--cwd", str(box), "--box", str(box),
                "--task-file", str(task), "--schema-file", str(schema), "--poll-s", "10"]
        reads = []
        submitted = False
        blocked = False

        def herdr(args, **kwargs):
            nonlocal submitted, blocked
            self.assertEqual(args[0], "herdr")
            op = args[1:3]
            if op == ["agent", "get"] and not submitted:
                return subprocess.CompletedProcess(args, 1, "", "missing")
            output = ""
            if op == ["agent", "prompt"]:
                submitted = True
            if op in (["agent", "wait"], ["agent", "get"]):
                blocked = True
                done = finish and len(reads) >= len(frames)
                if done:
                    state = json.loads((box / "n.state.json").read_text())
                    (box / f"n.{state['hash']}.result.json").write_text('{"value":42}')
                output = json.dumps({"result": {"agent": {"agent_status": "done" if done else "blocked"}}})
            if blocked:
                self.assertNotIn(args[2], ("send", "send-keys", "prompt", "run"))
                if args[2] == "read":
                    output = frames[min(len(reads), len(frames) - 1)]
                    reads.append(output)
                    self.assertLess(len(reads), 12)
            return subprocess.CompletedProcess(args, 0, output, "")

        out = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(drive.bounded_run, "run", side_effect=herdr), \
                mock.patch.object(drive.time, "sleep"), redirect_stdout(out), self.assertRaises(SystemExit) as exit_info:
            drive.main()
        return exit_info.exception.code, json.loads(out.getvalue()), reads

    def test_working_until_result(self):
        for field in ("login", "name"):
            with self.subTest(field=field):
                frame = f'115 - if c.get("{field}") == user\n• Working (1m 34s • esc to interrupt)'
                code, data, _ = self.drive("codex", frame, frame, finish=True)
                self.assertEqual((code, data["status"]), (0, "ok"), data)
                self.assertEqual(data["result"], {"value": 42})

    def test_prompt_and_quotation(self):
        prompts = [(kind, frame, "login_required") for kind, frame in LOGIN.items()]
        prompts.extend([
            ("claude", "Quick safety check: Is this a project you created or one you trust?\n"
             "  1. Yes, I trust this folder\n  2. No, exit", "trust_folder"),
            ("claude", "Allow Claude to read files outside the working directory?\n"
             "  1. Yes\n  2. No", "outside_cwd"),
        ])
        for kind, frame, reason in prompts:
            with self.subTest(kind=kind, reason=reason):
                code, data, reads = self.drive(kind, frame)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                if reason == "login_required":
                    self.assertEqual(reads, [frame])
                quote = f"文件中的畫面範例：\n```text\n{frame}\n```\n以上是說明文字。"
                code, data, _ = self.drive(kind, quote)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", "unknown"))

    def test_reread_until_stable_or_complete(self):
        partial = "Would you like to run the following command?\n\n  $ python3 -m unittest"
        complete = (partial + "\n\n› 1. Yes, proceed (y)\n"
                    "  2. Yes, and don't ask again for commands that start with `python3` (p)\n"
                    "  3. No, and tell Codex what to do differently (esc)")
        for final, reason in ((partial, "unknown"), (complete, "approval_prompt")):
            with self.subTest(reason=reason):
                frames = ["Would you like", partial, final]
                code, data, reads = self.drive("codex", *frames)
                self.assertEqual((code, data["status"], data["reason"]), (3, "blocked", reason))
                self.assertEqual(reads[:3], frames)
                self.assertEqual(data["screen"].strip(), final)
