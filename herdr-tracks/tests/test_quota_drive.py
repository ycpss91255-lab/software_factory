import io
import json
import subprocess
import sys
import time
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest import mock

import _paths
from fake_herdr import idle_pane
import herdr_drive as drive
from test_drive_login_screen import AGY_IDLE
from test_no_prompt_suggestion import box_screen
from test_quota_screen import AGY
from test_state_before_submit import STALLED, sent_result_path

CODEX_IDLE = """• DONE


› Ask Codex to do anything

  Context 14% used · weekly 92% left · <workdir>
  ← for agents · ? for shortcuts"""
TAIPEI = timezone(timedelta(hours=8))
REAL_RUN = subprocess.run


class QuotaDrive:
    def __init__(self, kind, screen, status="idle"):
        self.kind, self.screen, self.status = kind, screen, status
        self.root = Path(_paths.tmpdir())
        self.sent = []
        self.started = False
        self.on_prompt = lambda message: "{}"
        for name in ("task.md", "schema.json"):
            (self.root / name).write_text('{"type":"object"}')

    def command(self, argv, **kwargs):
        if argv[0] != "herdr":
            return REAL_RUN(argv, **kwargs)
        command, out = argv[1:3], "{}"
        if command == ["agent", "start"]:
            self.started = True
        elif command == ["pane", "process-info"]:
            out = json.dumps(idle_pane())
        elif command == ["pane", "split"]:
            out = json.dumps({"result": {"pane": {"pane_id": "p9"}}})
        elif command == ["agent", "prompt"]:
            self.sent.append("prompt")
            out = self.on_prompt(argv[4])
        elif command[1].startswith("send-"):
            self.sent.append(argv[1:])
        elif command[1] == "read":
            out = self.screen
        elif command in (["agent", "get"], ["agent", "wait"]):
            if not self.started:
                return subprocess.CompletedProcess(argv, 1, "", "agent not found")
            out = json.dumps({"result": {"agent": {"agent_status": self.status, "pane_id": "p9"}}})
        return subprocess.CompletedProcess(argv, 0, out, "")

    def run(self, poll_s=60, max_fixes=3):
        argv = ["drive", "--kind", self.kind, "--name", f"i7-{self.kind}-builder", "--use-pane", "p9",
                "--task-file", str(self.root / "task.md"), "--schema-file", str(self.root / "schema.json"),
                "--box", str(self.root / "box"), "--cwd", str(self.root), "--gh-user", "test",
                "--poll-s", str(poll_s), "--max-fixes", str(max_fixes)]
        out, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", argv), mock.patch.object(subprocess, "run", self.command), \
                mock.patch.object(time, "sleep"), redirect_stdout(out), redirect_stderr(io.StringIO()):
            try:
                drive.main()
            except SystemExit as end:
                code = end.code
        return code, json.loads(out.getvalue())


class QuotaDriveTest(unittest.TestCase):
    def assert_quota(self, code, result):
        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "quota"), result)
        self.assertIn("reset_at", result)

    def assert_agy_reset(self, reset_at):
        self.assertEqual(time.localtime(reset_at)[3:5], (3, 22))
        self.assertLess(abs(reset_at - time.time() - 43200), 43200 + 3700)

    def test_quota_before_dispatch_reports_reset_timestamp(self):
        run = QuotaDrive("agy", AGY)
        code, result = run.run()
        self.assertEqual(run.sent, [])
        self.assert_quota(code, result)
        self.assert_agy_reset(result["reset_at"])

    def test_evening_quota_reports_reset_on_the_next_day(self):
        evening = datetime(2026, 1, 15, 20, 0)

        class Clock(datetime):
            @classmethod
            def now(cls, tz=None):
                return cls.fromtimestamp(evening.timestamp(), tz)

        run = QuotaDrive("agy", AGY)
        with mock.patch.object(drive, "datetime", Clock), mock.patch.object(time, "time", evening.timestamp):
            code, result = run.run()
        self.assertEqual(run.sent, [])
        self.assert_quota(code, result)
        self.assertEqual(result["reset_at"], datetime(2026, 1, 16, 3, 22).timestamp())

    def test_quota_with_dated_reset_uses_the_named_timezone(self):
        reset = (datetime.now(TAIPEI) + timedelta(days=3)).replace(hour=10, minute=0, second=0, microsecond=0)
        screen = f"You've hit your weekly limit · resets {reset:%b} {reset.day}, 10am (Asia/Taipei)"
        run = QuotaDrive("claude", screen)
        code, result = run.run()
        self.assertEqual(run.sent, [])
        self.assert_quota(code, result)
        self.assertEqual(result["reset_at"], reset.timestamp())

    def test_quota_without_reset_reports_null(self):
        run = QuotaDrive("agy", AGY.replace(" Resets 3:22 AM.", ""))
        code, result = run.run()
        self.assertEqual(run.sent, [])
        self.assert_quota(code, result)
        self.assertIsNone(result["reset_at"])

    def test_quota_after_dispatch_is_not_a_start_or_result_failure(self):
        for reply, status in ((STALLED, "idle"), ("{}", "idle"), ("{}", "blocked")):
            with self.subTest(reply=reply, status=status):
                run = QuotaDrive("agy", AGY_IDLE)

                def on_prompt(message):
                    run.screen, run.status = AGY, status
                    return reply

                run.on_prompt = on_prompt
                code, result = run.run()
                self.assertEqual(run.sent, ["prompt"])
                self.assert_quota(code, result)
                self.assert_agy_reset(result["reset_at"])

    def test_same_task_continues_after_quota_without_using_a_retry(self):
        run = QuotaDrive("agy", AGY_IDLE)

        def on_prompt(message):
            if len(run.sent) == 1:
                run.screen = AGY
            else:
                Path(sent_result_path(message)).write_text("{}")
            return "{}"

        run.on_prompt = on_prompt
        self.assert_quota(*run.run(max_fixes=0))
        self.assertEqual(run.sent, ["prompt"])
        run.screen = AGY_IDLE
        code, result = run.run(max_fixes=0)
        self.assertEqual((code, result["status"]), (0, "ok"), result)
        self.assertEqual(run.sent, ["prompt", "prompt"])

    def test_stalled_prompt_with_quota_resumes_without_a_fix(self):
        run = QuotaDrive("agy", AGY_IDLE)
        messages = []

        def on_prompt(message):
            messages.append(message)
            if len(messages) == 1:
                run.screen = AGY
                return STALLED
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        run.on_prompt = on_prompt
        self.assert_quota(*run.run(max_fixes=0))
        self.assertEqual(run.sent, ["prompt"])
        run.screen = AGY_IDLE
        command = run.command

        def with_worker(argv, **kwargs):
            if run.started and argv[:3] == ["herdr", "pane", "process-info"]:
                info = {"foreground_processes": [{"name": "agy", "pid": worker.pid}]}
                out = json.dumps({"result": {"process_info": info}})
                return subprocess.CompletedProcess(argv, 0, out, "")
            return command(argv, **kwargs)

        run.command = with_worker
        with subprocess.Popen(["agy", "-c", "import sys; sys.stdin.read()"], executable=sys.executable,
                              stdin=subprocess.PIPE, cwd=run.root,
                              env={"GH_TOKEN": "dummy", "HERDR_TRACKS_AGENT": "1"}) as worker:
            code, result = run.run(max_fixes=0)
        self.assertEqual((code, result["status"]), (0, "ok"), result)
        self.assertEqual(run.sent, ["prompt", "prompt"])
        self.assertNotIn("上一次結果不合格", messages[1])

    def test_quoted_quota_screen_above_input_box_allows_dispatch(self):
        quote = f"文件中的提示如下：\n{AGY}\n\n以上為畫面說明。\n\n"
        for kind, idle in (("codex", CODEX_IDLE), ("claude", box_screen())):
            with self.subTest(kind=kind):
                run = QuotaDrive(kind, quote + idle, status="working")
                code, result = run.run(poll_s=0)
                self.assertEqual(run.sent, ["prompt"], result)
                self.assertEqual(code, 5, result)


if __name__ == "__main__":
    unittest.main()
