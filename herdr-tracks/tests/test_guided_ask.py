"""引導式問答（#252）：有 TTY 時逐題詢問（每題附說明與預設），答案先預覽寫入內容與位置、經同意才寫入 <ws>/.herdr-tracks/settings/。
輸入以假 TTY（isatty 為真的串流）代替；真的 TTY 由 test_guided_cli 的 pty 測試涵蓋。"""
import io
import json
import os
import unittest

from init_helpers import WsCase, init, snapshot

import guided


class FakeTTY(io.StringIO):
    def isatty(self):
        return True


def label(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("只能是小寫英數")
    return v


QA = guided.Question("qa", "key_a", "問題甲", "說明甲", label, default="dflt")
QB = guided.Question("qb", "key_b", "問題乙", "說明乙", label)


class AskBase(WsCase):
    def items(self):
        return [guided.question_item("pair", 1, [QA, QB], "要回答嗎？")]

    def run_session(self, text, items=None):
        out = io.StringIO()
        res = guided.session(self.ws, FakeTTY(text), out, home=self.home, items=items or self.items(), env={})
        return res, out.getvalue()

    def value(self, key):
        with open(guided.settings_path(self.ws, key)) as f:
            return json.load(f)["value"]


class AskTest(AskBase):
    def test_answers_are_shown_with_help_then_written_after_consent(self):
        res, out = self.run_session("abc\nxyz\ny\n")
        self.assertEqual((self.value("key_a"), self.value("key_b")), ("abc", "xyz"))
        self.assertEqual(sorted(os.path.basename(p) for p in res["written"]), ["key_a.json", "key_b.json"])
        for needle in ("問題甲", "說明甲", "問題乙", "說明乙", "Default: dflt"):
            self.assertIn(needle, out)
        # 預覽（內容與位置）要出現在同意提示之前
        self.assertIn(guided.settings_path(self.ws, "key_a"), out)
        self.assertLess(out.index(guided.settings_path(self.ws, "key_a")), out.rindex("Write these changes?"))

    def test_enter_accepts_the_declared_default_only_at_a_tty(self):
        self.run_session("\nxyz\ny\n")
        self.assertEqual(self.value("key_a"), "dflt")

    def test_declining_the_consent_writes_nothing(self):
        before = snapshot(self.tmp)
        for answer in ("n\n", "\n", "yes please\n", ""):
            res, _ = self.run_session("abc\nxyz\n" + answer)
            self.assertEqual(res["written"], [], answer)
            self.assertEqual(snapshot(self.tmp), before, answer)

    def test_rerun_is_idempotent_and_never_asks_answered_questions_again(self):
        self.run_session("abc\nxyz\ny\n")
        before = snapshot(self.tmp)
        res, out = self.run_session("")
        self.assertEqual(res["written"], [])
        self.assertNotIn("問題甲", out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_only_the_missing_question_is_asked(self):
        guided.write_answers(init.Context(self.ws, self.home, True), [(QA, "abc")])
        res, out = self.run_session("xyz\ny\n")
        self.assertNotIn("問題甲", out)
        self.assertIn("問題乙", out)
        self.assertEqual(self.value("key_a"), "abc")
        self.assertEqual(self.value("key_b"), "xyz")


if __name__ == "__main__":
    unittest.main()


class ValidationAndSkipTest(AskBase):
    def test_invalid_answer_is_reported_and_asked_again_without_writing(self):
        res, out = self.run_session("BAD VALUE\nabc\nxyz\ny\n")
        self.assertEqual(self.value("key_a"), "abc")
        self.assertIn("只能是小寫英數", out)
        self.assertEqual(out.count("問題甲"), 1)      # 題目只顯示一次，錯了只提示原因並重問
        self.assertEqual(res["answered"], ["qa", "qb"])

    def test_empty_answer_without_default_is_asked_again(self):
        _, out = self.run_session("abc\n\nxyz\ny\n")
        self.assertEqual(self.value("key_b"), "xyz")
        self.assertIn("skip", out)

    def test_invalid_answers_never_reach_disk_even_if_the_user_gives_up(self):
        before = snapshot(self.tmp)
        res, _ = self.run_session("BAD\nBAD\n")       # EOF：放棄
        self.assertEqual(res["written"], [])
        self.assertEqual(snapshot(self.tmp), before)

    def test_skip_leaves_the_question_missing_and_is_recorded_as_skipped(self):
        res, out = self.run_session("/skip\nxyz\ny\n")
        self.assertEqual(res["skipped"], ["qa"])
        self.assertEqual(res["answered"], ["qb"])
        self.assertEqual(self.value("key_b"), "xyz")
        self.assertFalse(os.path.exists(guided.settings_path(self.ws, "key_a")))   # 預設值不會因為跳過而被寫入
        self.assertEqual(guided.status(init.Context(self.ws, self.home), [QA, QB]).state, "missing")

    def test_skipped_question_is_asked_again_on_the_next_run(self):
        self.run_session("/skip\n/skip\n")
        _, out = self.run_session("abc\nxyz\ny\n")
        self.assertIn("問題甲", out)
        self.assertEqual(self.value("key_a"), "abc")

    def test_skip_everything_writes_nothing_and_asks_no_consent(self):
        before = snapshot(self.tmp)
        res, out = self.run_session("/skip\n/skip\n")
        self.assertEqual(res["skipped"], ["qa", "qb"])
        self.assertNotIn("Write these changes?", out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_eof_marks_the_remaining_questions_as_skipped(self):
        res, _ = self.run_session("abc\n")
        self.assertEqual(res["skipped"], ["qb"])
        self.assertEqual(res["written"], [])      # 沒有同意的輸入，不寫
