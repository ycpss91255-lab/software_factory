"""引導式設定的題目註冊介面（#252）：項目以 Item(questions=…) 宣告題目（id、說明、驗證函式、預設、目的設定鍵）；
註冊時驗證宣告，壞宣告一律拒絕；示範項目 guided-demo 只在測試（run_with_demo.py 注入），init 只列出、不代答、不寫入。"""
import json
import os
import subprocess
import sys
import unittest

from init_helpers import WsCase, init, snapshot

import guided

WRAP = os.path.join(os.path.dirname(__file__), "run_with_demo.py")


def nonempty(v):
    v = v.strip()
    if not v:
        raise ValueError("不可為空")
    return v


def q(**kw):
    base = dict(id="demo-q", key="demo_q", prompt="填一個值", help="說明文字", validate=nonempty)
    base.update(kw)
    return guided.Question(**base)


class QuestionDeclarationTest(unittest.TestCase):
    def test_valid_question_with_default_is_accepted(self):
        guided.validate_questions([q(default="abc")])

    def test_bad_declarations_are_rejected(self):
        bad = [q(id="Bad Id"), q(id=""), q(key="../escape"), q(key="a/b"), q(key=""), q(prompt=" "),
               q(help=""), q(validate=None), q(validate="not callable"), q(default=""), q(default="   ")]
        for item in bad:
            with self.assertRaises(init.InitError, msg=repr(item)):
                guided.validate_questions([item])

    def test_default_must_pass_its_own_validator(self):
        def digits(v):
            if not v.isdigit():
                raise ValueError("只能是數字")
            return v
        with self.assertRaises(init.InitError):
            guided.validate_questions([q(validate=digits, default="abc")])

    def test_duplicate_id_or_key_inside_one_item_is_rejected(self):
        with self.assertRaises(init.InitError):
            guided.validate_questions([q(), q(key="other")])
        with self.assertRaises(init.InitError):
            guided.validate_questions([q(), q(id="other-q")])


class ItemRegistrationTest(unittest.TestCase):
    def mk(self, name, *qs):
        return guided.question_item(name, 1, list(qs), "要回答嗎？")

    def test_question_item_is_registered_with_its_questions(self):
        reg = []
        it = init.register(self.mk("one", q()), reg)
        self.assertEqual([x.id for x in it.questions], ["demo-q"])

    def test_same_question_id_or_key_in_two_items_is_rejected(self):
        reg = []
        init.register(self.mk("one", q()), reg)
        with self.assertRaises(init.InitError):
            init.register(self.mk("two", q(key="other")), reg)
        with self.assertRaises(init.InitError):
            init.register(self.mk("three", q(id="other-q")), reg)

    def test_item_with_invalid_questions_is_rejected_at_register(self):
        with self.assertRaises(init.InitError):
            init.register(self.mk("one", q(key="../x")), [])


class DemoItemTest(WsCase):
    def go(self, *args, expect=0):
        p = subprocess.run([sys.executable, "-I", WRAP, "init", "--ws", self.ws, "--home", self.home, *args],
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, expect, p.stdout + p.stderr)
        return p.stdout + p.stderr

    def test_demo_item_is_listed_missing_with_ask_action_and_not_written_by_apply(self):
        plan = json.loads(self.go("--json", "--only", "guided-demo", expect=3))
        row = plan["items"][0]
        self.assertEqual((row["name"], row["state"], row["action"]), ("guided-demo", "missing", "ask"))
        self.assertIn("init.py --ws", self.go("--only", "guided-demo", expect=3))     # 引導式項目改由互動模式回答（#275）
        self.go("--apply", "--yes", "--only", "guided-demo")
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "settings")))
        row = json.loads(self.go("--json", "--only", "guided-demo", expect=3))["items"][0]
        self.assertEqual(row["state"], "missing")

    def test_dry_run_writes_nothing(self):
        before = snapshot(self.tmp)
        self.go("--only", "guided-demo", expect=3)
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
