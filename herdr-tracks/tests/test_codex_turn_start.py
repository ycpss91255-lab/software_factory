import io
import json
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import fake_herdr  # noqa: E402
import herdr_drive as hd  # noqa: E402
from test_state_before_submit import STALLED, SentDrive  # noqa: E402

PILOT_SCREEN = """  長的單一字詞（核准提示換行時會被硬切而無法判讀；gh api 改
  用 -f／-F 帶欄位或環境變數，#547）。最後只回覆 DONE。


■ Failed to start turn: the selected permission profile
cannot be safely represented by the legacy app-server
sandbox policy; select a named or legacy-compatible
permission profile


› 請完整閱讀並執行 /ws/.box/i391-codex-tester-r9.task.md。完成後
  把結果以 JSON 寫到 /ws/.box/i391-codex-tester-
  r9.c9d0aac2de90d97f.result.json（直接寫入）。最後只回覆 DONE。
"""

NARROW_SCREEN = """■ Failed to start
turn: the selected
permission profile
cannot be safely
represented by the
legacy app-server
sandbox policy;
select a named or
legacy-
compatible
permission profile

› 請完整閱讀並執行
"""

REASON = ("the selected permission profile cannot be safely represented by the legacy app-server sandbox policy; "
          "select a named or legacy-compatible permission profile")


class TurnFailDrive(SentDrive):
    def __init__(self, screen_text, reply=None, status="working"):
        super().__init__(reply)
        self.turn_screen, self.turn_status = screen_text, status

    def herdr(self, *a, check=True):
        if a[:2] == ("pane", "process-info"):
            return fake_herdr.idle_pane()
        if a[:2] == ("agent", "start"):
            self.started = True
        return super().herdr(*a, check=check)

    def screen(self, name, lines=80):
        return self.turn_screen if self.prompts else super().screen(name, lines)

    def status(self, name):
        return self.turn_status

    def run_polling(self):
        return self.run(poll_s=30)

    def run(self, poll_s=0):
        self.started = False
        argv = ["herdr_drive.py", "--name", self.name, "--task-file", self.task, "--schema-file", self.schema,
                "--use-pane", "pW", "--gh-user", "tester", "--kind", "codex", "--box", self.box,
                "--cwd", self.tmp, "--poll-s", str(poll_s),
                "--role", "tester"]
        out, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stderr", io.StringIO()), \
                mock.patch.object(hd, "herdr", side_effect=self.herdr), \
                mock.patch.object(hd, "agent_status", side_effect=lambda n: self.status(n) if self.started else None), \
                mock.patch.object(hd, "screen", side_effect=self.screen), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out):
            try:
                hd.main()
            except SystemExit as e:
                code = e.code
        lines = out.getvalue().strip().splitlines()
        return code, json.loads(lines[-1]) if lines else {}


class CodexTurnStartFailureTest(unittest.TestCase):
    def assert_turn_failure(self, data):
        self.assertEqual(data.get("status"), "failed", data)
        self.assertEqual(data.get("reason"), "codex_turn_start_failed", data)
        self.assertNotIn("沒有開始動作", data["error"])
        self.assertIn(REASON, data["error"])
        self.assertIn("重新啟動", data["error"])
        self.assertIn("screen", data)

    def test_codex_turn_error_before_dispatch_stops_without_sending(self):
        d = TurnFailDrive(PILOT_SCREEN, reply=STALLED)
        with mock.patch.object(d, "screen", return_value=PILOT_SCREEN):
            code, data = d.run()
        self.assertEqual(d.prompts, [])
        self.assertEqual(d.keys, [])
        self.assertEqual(code, 4, data)
        self.assertEqual(data.get("reason"), "codex_turn_start_failed", data)

    def test_stalled_prompt_with_codex_turn_error_reports_the_codex_reason(self):
        d = TurnFailDrive(PILOT_SCREEN, reply=STALLED)
        code, data = d.run()
        self.assertEqual(code, 4, data)
        self.assert_turn_failure(data)

    def test_codex_turn_error_is_recognised_when_wrapped_in_a_narrow_pane(self):
        d = TurnFailDrive(NARROW_SCREEN, reply=STALLED)
        code, data = d.run()
        self.assertEqual(code, 4, data)
        self.assert_turn_failure(data)

    def test_idle_agent_with_codex_turn_error_is_not_resubmitted(self):
        d = TurnFailDrive(PILOT_SCREEN, status="idle")
        code, data = d.run_polling()
        self.assertEqual(code, 4, data)
        self.assert_turn_failure(data)
        self.assertEqual(len(d.prompts), 1)

    def test_stalled_prompt_without_codex_turn_error_keeps_the_generic_report(self):
        d = TurnFailDrive("› ", reply=STALLED, status="idle")
        code, data = d.run()
        self.assertEqual(code, 4, data)
        self.assertNotEqual(data.get("reason"), "codex_turn_start_failed")
        self.assertIn("沒有開始動作", data["error"])

    def test_error_text_inside_the_input_box_is_not_a_turn_failure(self):
        rule = "─" * 40
        screen = f"{rule}\n> Failed to start turn: 這是使用者打的字\n{rule}\n"
        d = TurnFailDrive(screen, reply=STALLED, status="idle")
        code, data = d.run()
        self.assertEqual(code, 4, data)
        self.assertNotEqual(data.get("reason"), "codex_turn_start_failed")
        self.assertIn("沒有開始動作", data["error"])


if __name__ == "__main__":
    unittest.main()
