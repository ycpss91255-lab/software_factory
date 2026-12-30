import unittest
from pathlib import Path

from test_quota_drive import AGY, QuotaDrive, sent_result_path


IDLE = """• DONE

› Ask Codex to do anything
"""
STATUS = """
  GPT-6.3-Astra low · Context 64% used · weekly 48% left · ~/ws/worktree/9/demo ·
  fix/9-demo · +640 -138
  ← for agents · ? for shortcuts
"""


class CodexIdleTest(unittest.TestCase):
    def assert_dispatch_once(self, screen):
        run = QuotaDrive("codex", screen)

        def complete(message):
            Path(sent_result_path(message)).write_text("{}")
            return "{}"

        run.on_prompt = complete
        code, result = run.run(max_fixes=0)
        self.assertEqual(run.sent, ["prompt"], result)
        self.assertEqual((code, result["status"]), (0, "ok"), result)

    def test_idle_dispatch_independent_of_status(self):
        reordered = STATUS.replace("GPT-6.3-Astra low · Context 64% used · weekly 48% left",
                                   "weekly 48% left · Context 64% used · GPT-6.3-Astra low")
        for status in (STATUS, reordered, "\n  weekly 48% left\n  ← for agents · ? for shortcuts\n", ""):
            with self.subTest(status=status):
                self.assert_dispatch_once(IDLE + status)

    def test_quoted_quota_above_idle_codex_allows_dispatch(self):
        quote = f"文件中的提示如下：\n{AGY}\n\n以上為畫面說明。\n\n"
        self.assert_dispatch_once(quote + IDLE + STATUS)

    def test_idle_dispatch_with_warnings_after_shortcuts(self):
        screen = """• DONE


› Ask Codex to do anything

  GPT-6.3 Astra low · Context 59% used · weekly 43% left · ~/ws/worktree/9/demo ·
  fix/9-demo · +289 -20
  ← for agents · ? for shortcuts                                         ⚠ 2 warnings · f2 to view
"""
        for prefix in ("", f"文件中的提示如下：\n{AGY}\n\n以上為畫面說明。\n\n"):
            with self.subTest(quoted_quota=bool(prefix)):
                self.assert_dispatch_once(prefix + screen)

    def test_idle_dispatch_with_status_without_shortcut_hint(self):
        self.assert_dispatch_once(IDLE + STATUS.split("  ← for agents")[0])

    def test_quoted_quota_above_any_idle_input_allows_dispatch(self):
        quote = f"文件中的提示如下：\n{AGY}\n\n以上為畫面說明。\n\n"
        screens = {"partial_status": IDLE + "\n  weekly 48% left\n  ← for agents · ? for shortcuts\n",
                   "no_status": IDLE,
                   "no_shortcut_hint": IDLE + STATUS.split("  ← for agents")[0],
                   "empty_input": "• DONE\n\n› "}
        for name, screen in screens.items():
            with self.subTest(screen=name):
                self.assert_dispatch_once(quote + screen)

    CONTEXT_FIRST = "\n  Context 14% used · weekly 92% left · ~/ws\n  ← for agents · ? for shortcuts\n"

    def assert_blocked_without_input(self, screen, reason):
        run = QuotaDrive("codex", screen)
        code, result = run.run(max_fixes=0)
        self.assertEqual(run.sent, [], result)
        self.assertEqual((code, result["status"], result["reason"]), (3, "blocked", reason), result)

    def test_nonempty_input_without_status_gets_no_input(self):
        screens = {"paragraphs": "› 第一段\n\n  第二段",
                   "numbered_list": "› 前一個任務\n\n  1. 第一項\n  2. 第二項",
                   "single_line": "› 未送出的內容"}
        for name, screen in screens.items():
            with self.subTest(screen=name):
                self.assert_blocked_without_input(screen, "unknown")

    def test_draft_with_unrecognized_status_still_gets_no_input(self):
        warning = "                 ⚠ 2 warnings · f2 to view"
        draft = "• DONE\n\n› 未送出的內容\n"
        screens = {"wrapped_with_warning": draft + STATUS.rstrip("\n") + warning,
                   "context_first_with_warning": draft + self.CONTEXT_FIRST.rstrip("\n") + warning,
                   "wrapped_without_hint": draft + STATUS.split("  ← for agents")[0],
                   "context_first_without_hint": draft + self.CONTEXT_FIRST.split("  ← for agents")[0],
                   "partial_with_hint": draft + "\n  weekly 48% left\n  ← for agents · ? for shortcuts\n",
                   "partial_without_hint": draft + "\n  weekly 48% left\n",
                   "starts_with_placeholder": "• DONE\n\n› Ask Codex to do anything 請修正\n"}
        for name, screen in screens.items():
            with self.subTest(screen=name):
                self.assert_blocked_without_input(screen, "unknown")

    def test_single_line_draft_still_dispatches_once(self):
        self.assert_dispatch_once("• DONE\n\n› 未送出的內容\n" + self.CONTEXT_FIRST)

    def test_multiline_draft_still_gets_no_input(self):
        for name, status in (("context_first", self.CONTEXT_FIRST), ("wrapped", STATUS)):
            with self.subTest(status=name):
                self.assert_blocked_without_input("• DONE\n\n› 未送出的內容\n  第二行\n" + status, "unknown")

    def test_draft_with_blank_line_between_paragraphs_gets_no_input(self):
        for name, status in (("context_first", self.CONTEXT_FIRST), ("wrapped", STATUS)):
            with self.subTest(status=name):
                self.assert_blocked_without_input("• DONE\n\n› 第一段\n\n  第二段\n" + status, "unknown")

    def test_input_row_followed_by_output_gets_no_input(self):
        screens = {"submitted_task": "› 前一個任務\n\n• 已讀取檔案，正在整理結果。",
                   "longer_output": "› 前一個任務\n\n• 已讀取檔案。\n\n• 正在整理結果。\n\n  第一項\n  第二項",
                   "quoted_idle_screen": IDLE + STATUS + "\n以上是說明文字。"}
        for name, screen in screens.items():
            with self.subTest(screen=name):
                self.assert_blocked_without_input(screen, "unknown")

    def test_indented_output_below_input_row_gets_no_input(self):
        screens = {"quoted_idle_screen": IDLE + STATUS + "\n  以上是說明文字。",
                   "submitted_task": "› 前一個任務\n\n  - 第一項\n  - 第二項"}
        for name, screen in screens.items():
            with self.subTest(screen=name):
                self.assert_blocked_without_input(screen, "unknown")

    def test_approval_below_submitted_task_gets_no_input(self):
        approval = ("  Would you like to run the following command?\n\n  $ git add a.py\n\n"
                    "› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)")
        self.assert_blocked_without_input("› 前一個任務\n\n• 執行中\n\n" + approval, "approval_prompt")
