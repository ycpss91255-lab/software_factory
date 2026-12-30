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
