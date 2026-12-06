"""init 互動模式一次確認（#400）：先顯示精簡計畫（要寫入什麼、寫到哪、為何必要），需要數值的題目在同一輪列出建議值
（Enter 採用），最後只問一次「全部套用？[y/N]」；y 才寫入，輸入 e 進入現行逐項流程。
已完成的項目不列；衝突與需手動處理的項目另列，不算在全部套用裡；高風險（explicit_consent）仍須親手輸入。
強制點：init.interact_all 與 main；繞過測試：非 TTY 輸入 y、空輸入、N、EOF 皆不寫入。真 pty 端到端走 run_with_demo.py。"""
import io
import json
import os
import subprocess
import sys
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot
from test_init_interact_cli import TOOL, env_with, run_pty

import guided

APPLY = "Apply all?"


class FakeTTY(io.StringIO):
    reads = 0

    def isatty(self):
        return True

    def readline(self, *a):
        FakeTTY.reads += 1
        return super().readline(*a)


def label(v):
    v = v.strip()
    if not v.isalnum() or not v.islower():
        raise ValueError("只能是小寫英數")
    return v


def phrase(v):
    if v.strip() != "i-agree":
        raise ValueError("必須輸入 i-agree")
    return "i-agree"


QA = guided.Question("qa", "key_a", "問題甲", "說明甲", label, default="dflt")


class Base(WsCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = FakeItem("alpha"), FakeItem("beta")

    def reg(self, *extra):
        return [self.a.item(), self.b.item(), *extra]

    def go(self, text, registry=None, env=None):
        out = io.StringIO()
        res = init.interact_all(self.ws, FakeTTY(text), out, home=self.home,
                                registry=registry if registry is not None else self.reg(), env={} if env is None else env)
        return res, out.getvalue()

    def marker(self):
        with open(init.marker_path(self.ws), encoding="utf-8") as f:
            return json.load(f)["items"]

    def exists(self, item):
        return os.path.exists(os.path.join(self.ws, ".herdr-tracks", item.filename))

    def value(self, key):
        with open(guided.settings_path(self.ws, key), encoding="utf-8") as f:
            return json.load(f)["value"]


class SingleConfirmTest(Base):
    def test_plain_items_need_exactly_one_confirmation(self):
        FakeTTY.reads = 0
        res, out = self.go("y\n")
        self.assertEqual(FakeTTY.reads, 1)
        self.assertEqual(out.count(APPLY), 1)
        self.assertNotIn("[Y/n/s]", out)
        self.assertTrue(self.exists(self.a) and self.exists(self.b))
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"alpha": "done", "beta": "done"})
        self.assertTrue(res["written"])
        self.assertEqual(res["code"], 0)

    def test_plan_shows_what_where_and_why_before_the_single_prompt(self):
        _, out = self.go("y\n")
        prompt = out.index(APPLY)
        for needle in ("[alpha]", "alpha.txt", "要建立 alpha.txt 嗎？", "[beta]", init.marker_path(self.ws)):
            self.assertIn(needle, out[:prompt])

    def test_value_and_confirmation_happen_in_the_same_round_enter_takes_the_suggestion(self):
        pair = guided.question_item("pair", 1, [QA], "要回答嗎？")
        res, out = self.go("\ny\n", registry=self.reg(pair))
        prompt = out.index(APPLY)
        self.assertIn("問題甲", out[:prompt])
        self.assertIn("dflt", out[:prompt])
        self.assertEqual(out.count(APPLY), 1)
        self.assertNotIn("[Y/n/s]", out)
        self.assertEqual(self.value("key_a"), "dflt")
        self.assertEqual(self.marker()["pair"]["state"], "done")
        self.assertEqual(res["code"], 0)

    def test_typed_value_replaces_the_suggestion_and_bad_values_are_asked_again(self):
        pair = guided.question_item("pair", 1, [QA], "要回答嗎？")
        res, out = self.go("BAD VALUE\nabc\ny\n", registry=[pair])
        self.assertIn("只能是小寫英數", out)
        self.assertEqual(self.value("key_a"), "abc")
        self.assertEqual(res["code"], 0)

    def test_skipped_value_leaves_only_that_item_missing(self):
        pair = guided.question_item("pair", 1, [QA], "要回答嗎？")
        res, _ = self.go("/skip\ny\n", registry=self.reg(pair))
        self.assertFalse(os.path.exists(guided.settings_path(self.ws, "key_a")))
        self.assertTrue(self.exists(self.a) and self.exists(self.b))
        self.assertEqual(self.marker()["pair"]["state"], "missing")
        self.assertEqual(res["skipped"], ["pair"])
        self.assertEqual(res["code"], 3)

    def test_done_items_are_not_listed_in_the_plan(self):
        os.makedirs(os.path.join(self.ws, ".herdr-tracks"))
        with open(os.path.join(self.ws, ".herdr-tracks", "beta.txt"), "w") as f:
            f.write("beta")
        _, out = self.go("y\n")
        self.assertNotIn("beta", out[:out.index(APPLY)])
        self.assertTrue(self.exists(self.a))

    def test_conflict_and_manual_items_are_marked_with_what_to_do_and_not_applied(self):
        gamma = FakeItem("gamma", conflict=True)
        manual = init.Item("manual", 1, lambda ctx: init.Status("missing", "請以 PR 補上 X"), "要補 X 嗎？",
                           lambda ctx: self.fail("manual_only 不能被套用"), manual_only=True)
        res, out = self.go("y\n", registry=[self.a.item(), gamma.item(), manual])
        plan = out[:out.index(APPLY)]
        self.assertIn("Not included", plan)
        for needle in ("[gamma]", "已存在但內容不同", "[manual]", "請以 PR 補上 X"):
            self.assertIn(needle, plan[plan.index("Not included"):])
        self.assertEqual(gamma.applied, 0)
        self.assertTrue(self.exists(self.a))
        self.assertEqual(self.marker()["gamma"]["state"], "conflict")

    def test_nothing_to_do_asks_nothing(self):
        self.go("y\n")
        before = snapshot(self.tmp)
        FakeTTY.reads = 0
        res, out = self.go("")
        self.assertEqual(FakeTTY.reads, 0)
        self.assertNotIn(APPLY, out)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(res["code"], 0)

    def test_marker_only_change_is_confirmed_once(self):
        os.makedirs(os.path.join(self.ws, ".herdr-tracks"))
        for n in ("alpha.txt", "beta.txt"):
            with open(os.path.join(self.ws, ".herdr-tracks", n), "w") as f:
                f.write(n)
        res, out = self.go("y\n")
        self.assertEqual(out.count(APPLY), 1)
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"alpha": "done", "beta": "done"})
        self.assertEqual(res["code"], 0)


class HighRiskTest(Base):
    def hard(self):
        self.h = FakeItem("hard")
        it = self.h.item()
        it.explicit_consent = True
        return it

    def test_high_risk_item_is_asked_in_the_same_round_and_enter_is_not_consent(self):
        res, out = self.go("\ny\ny\n", registry=[self.a.item(), self.hard()])
        self.assertEqual(out.count(APPLY), 1)
        self.assertIn("[y/n/s]", out)
        self.assertTrue(self.exists(self.h) and self.exists(self.a))
        self.assertEqual(res["code"], 0)

    def test_skipping_the_high_risk_item_leaves_it_missing(self):
        res, _ = self.go("s\ny\n", registry=[self.a.item(), self.hard()])
        self.assertFalse(self.exists(self.h))
        self.assertTrue(self.exists(self.a))
        self.assertEqual(res["code"], 3)

    def test_high_risk_question_refuses_enter_and_the_bulk_y(self):
        q = guided.Question("risky", "risky_key", "請輸入同意詞", "同意詞是 i-agree",
                            phrase, explicit_consent=True)
        risky = guided.question_item("risky", 1, [q], "要同意嗎？")
        before = snapshot(self.tmp)
        res, _ = self.go("\ny\n/skip\ny\n", registry=[risky])
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(res["code"], 3)


class BypassTest(Base):
    def test_empty_n_garbage_and_eof_at_the_single_prompt_write_nothing(self):
        before = snapshot(self.tmp)
        for ans in ("", "\n", "N\n", "n\n", "no\n", "maybe\n", "yes please\n"):
            res, out = self.go(ans)
            self.assertFalse(res["written"], repr(ans))
            self.assertEqual(snapshot(self.tmp), before, repr(ans))
            self.assertEqual(res["code"], 3, repr(ans))

    def test_non_tty_input_y_is_refused_before_reading_or_writing(self):
        before = snapshot(self.tmp)
        FakeTTY.reads = 0

        class Pipe(io.StringIO):
            def readline(self, *a):
                FakeTTY.reads += 1
                return super().readline(*a)
        with self.assertRaises(guided.NotInteractive):
            init.interact_all(self.ws, Pipe("y\n"), io.StringIO(), home=self.home, registry=self.reg(), env={})
        self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_environment_is_refused_even_with_a_tty(self):
        before = snapshot(self.tmp)
        FakeTTY.reads = 0
        with self.assertRaises(guided.AgentRefused):
            self.go("y\n", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)


class ItemByItemTest(Base):
    def test_e_enters_the_existing_item_by_item_flow(self):
        res, out = self.go("e\ny\nn\n\n")
        self.assertIn("[Y/n/s]", out[out.index(APPLY):])
        self.assertIn("Write these changes?", out)
        self.assertTrue(self.exists(self.a))
        self.assertFalse(self.exists(self.b))
        self.assertEqual(res["skipped"], ["beta"])
        self.assertEqual(res["code"], 3)

    def test_e_after_values_discards_them_and_asks_again_item_by_item(self):
        pair = guided.question_item("pair", 1, [QA], "要回答嗎？")
        res, out = self.go("abc\ne\ny\ny\nxyz\ny\n", registry=self.reg(pair))
        self.assertEqual(self.value("key_a"), "xyz")
        self.assertEqual(res["code"], 0)


class CliTest(WsCase):
    def args(self):
        return ["--ws", self.ws, "--home", self.home, "--only", "trust", "--only", "guided-demo"]

    def test_real_tty_default_flow_takes_the_suggestion_and_one_confirmation(self):
        rc, out = run_pty(self.args(), "\ny\n")
        self.assertEqual(rc, 0, out)
        self.assertEqual(out.count(APPLY), 1)
        self.assertNotIn("[Y/n/s]", out)
        with open(os.path.join(self.ws, ".herdr-tracks", "settings", "demo_label.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["value"], "demo")

    def test_real_tty_enter_at_the_single_prompt_writes_nothing(self):
        before = snapshot(self.tmp)
        rc, out = run_pty(self.args(), "\n\n")
        self.assertEqual(rc, 3, out)
        self.assertEqual(snapshot(self.tmp), before)

    def test_piped_y_is_ignored(self):
        before = snapshot(self.tmp)
        p = subprocess.run([sys.executable, "-I", TOOL, "init", *self.args()], input="\ny\n", capture_output=True,
                           text=True, env=env_with())
        self.assertEqual(p.returncode, 3, p.stdout + p.stderr)
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
