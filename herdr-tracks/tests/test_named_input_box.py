import os
import unittest
from unittest import mock

from test_collapsed_command_prompt import GH_H10
from test_no_prompt_suggestion import RULE, box_screen
from test_state_before_submit import PILOT_STATE_HASH
from test_unsent_wrapped import WrappedDrive


NAMED = "───────────────── sf-i682-review-final ─"


class NamedDrive(WrappedDrive):
    top = NAMED
    bottom = RULE

    def screen(self, name, lines=80):
        if "\n" in self.draft:
            screen = box_screen(*self.draft.splitlines())
        else:
            screen = super().screen(name, lines)
        prefix, body, suffix = screen.split(RULE)
        return prefix + self.top + body + self.bottom + suffix


class NamedInputBoxTest(unittest.TestCase):
    def test_retry_wrapped_task_once(self):
        for top in (RULE, NAMED, "─" * 24 + " sf-i123456789-review-standards-round-12345 ─"):
            with self.subTest(top=top):
                d = NamedDrive()
                d.top = top
                d.retry_starts = True
                code, data = d.run("claude")
                self.assertEqual((code, data.get("agent_status"), d.keys), (5, "working", ["enter"]))
                self.assertEqual(d.state()["hash"], d.new)

    def test_failed_retry_restores_state(self):
        d = NamedDrive()
        d.prior(PILOT_STATE_HASH)
        before = d.state()
        with mock.patch.dict(os.environ, HERDR_PROMPT_RETRIES="1"):
            code, data = d.run("claude")
        self.assertEqual((code, data["status"], d.keys), (4, "failed", ["enter"]))
        self.assertEqual(d.state(), before)

    def test_clear_before_dispatch(self):
        d = NamedDrive()
        d.reply = None
        d.draft = "上一輪殘留文字"
        code, data = d.run("claude")
        self.assertEqual((code, data.get("agent_status"), d.keys), (5, "working", ["ctrl+u"]))

    def test_approval_text_only_blocks_outside_box(self):
        for outside in (True, False):
            with self.subTest(outside=outside):
                d = NamedDrive()
                d.reply = None
                if outside:
                    d.banner = GH_H10
                else:
                    d.draft = "範例" + GH_H10
                code, data = d.run("claude")
                if outside:
                    self.assertEqual((code, data.get("reason"), d.keys), (3, "approval_prompt", []))
                else:
                    self.assertEqual((code, data.get("agent_status"), d.keys), (5, "working", ["ctrl+u"]))

    def test_output_separators_do_not_trigger_keys(self):
        for top, bottom in ((RULE + " build output ─", RULE), (RULE + " sf-i682-review-final", RULE),
                            (RULE, NAMED)):
            with self.subTest(top=top, bottom=bottom):
                d = NamedDrive()
                d.top, d.bottom = top, bottom
                d.draft = "一般輸出"
                d.reply = None
                code, data = d.run("claude")
                self.assertEqual((code, data["status"], data["reason"], d.keys, d.prompts),
                                 (3, "blocked", "unknown", [], []))
                self.assertEqual((code, data["status"], d.prompts, d.keys), (3, "blocked", [], []))

    def test_empty_input_below_output_separators_needs_no_clear(self):
        for top, bottom in ((RULE + " build output ─", RULE), (RULE + " sf-i682-review-final", RULE),
                            (RULE, NAMED)):
            with self.subTest(top=top, bottom=bottom):
                d = WrappedDrive()
                d.banner = f"{top}\n❯ 一般輸出\n{bottom}"
                d.reply = None
                code, data = d.run("claude")
                self.assertEqual((code, data.get("agent_status"), d.keys), (5, "working", []))
                self.assertEqual(len(d.prompts), 1)
