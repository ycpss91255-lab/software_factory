"""init 互動模式的 Enter 預設（#290）：一般項目（y／n／s）與最終寫入確認，只按 Enter 等同 y（提示 [Y/n/s]、[Y/n]）；
亂打仍重問、不算同意；explicit_consent（高風險同意）的項目與題目不接受 Enter 也不套預設，必須親手輸入。
輸入以假 TTY 代替；真 TTY 見 test_init_enter_default_cli。"""
import dataclasses
import io
import json
import os
import unittest
from unittest import mock

from fake_docker import FakeDocker
from init_helpers import FakeItem, WsCase, init, snapshot

import dockerenv
import guided
import sandbox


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


def hard_item(name="hard"):
    f = FakeItem(name)
    it = f.item()
    return f, dataclasses.replace(it, explicit_consent=True)


class Base(WsCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = FakeItem("alpha"), FakeItem("beta")

    def go(self, text, registry=None, env=None):
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY(text), out, home=self.home, registry=registry or [self.a.item(), self.b.item()],
                            env={} if env is None else env)
        return res, out.getvalue()

    def exists(self, f):
        return os.path.exists(os.path.join(self.ws, ".herdr-tracks", f.filename))


class PlainItemEnterTest(Base):
    def test_prompt_shows_the_default_and_enter_takes_y_for_items_and_the_final_confirmation(self):
        res, out = self.go("\n\n\n")
        self.assertIn("[Y/n/s]", out)
        self.assertIn("[Y/n]", out)
        self.assertNotIn("[y/N]", out)
        self.assertTrue(self.exists(self.a) and self.exists(self.b))
        self.assertTrue(res["written"])
        self.assertEqual(res["code"], 0)

    def test_n_and_s_are_still_respected_and_blank_variants_count_as_enter(self):
        res, _ = self.go("n\n  \n\n")             # alpha 回 n；beta 只打空白視為 Enter；最終 Enter
        self.assertFalse(self.exists(self.a))
        self.assertTrue(self.exists(self.b))
        self.assertEqual(res["skipped"], ["alpha"])
        res, _ = self.go("s\n", registry=[self.a.item()])
        self.assertEqual(res["skipped"], ["alpha"])
        self.assertFalse(self.exists(self.a))

    def test_garbage_is_asked_again_and_is_not_consent(self):
        res, out = self.go("maybe\nyy\n\n\n", registry=[self.a.item()])    # 亂打兩次重問，Enter 採 y，最終 Enter
        self.assertEqual(out.count("Please enter y, n or s"), 2)
        self.assertTrue(self.exists(self.a))
        before = snapshot(self.tmp)
        res, out = self.go("maybe\n", registry=[self.b.item()])             # 只有亂打然後 EOF：視為跳過，不寫入
        self.assertEqual(res["skipped"], ["beta"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_final_confirmation_only_accepts_enter_or_y_and_garbage_or_n_writes_nothing(self):
        before = snapshot(self.tmp)
        for ans in ("n\n", "no\n", "maybe\n", "yes please\n", ""):
            res, _ = self.go("y\n" + ans, registry=[self.a.item()])
            self.assertFalse(res["written"], repr(ans))
            self.assertEqual(snapshot(self.tmp), before, repr(ans))
        for ans in ("\n", "y\n", "yes\n", "  \n"):
            res, _ = self.go("y\n" + ans, registry=[self.a.item()])
            self.assertTrue(res["written"], repr(ans))
            os.remove(os.path.join(self.ws, ".herdr-tracks", self.a.filename))
            os.remove(init.marker_path(self.ws))

    def test_skipping_everything_still_asks_no_final_confirmation(self):
        _, out = self.go("s\ns\n")
        self.assertNotIn("Write these changes?", out)


class GuidedQuestionUnchangedTest(Base):
    QA = guided.Question("qa", "key_a", "問題甲", "說明甲", label, default="dflt")

    def test_guided_question_with_a_default_still_takes_enter_and_validation_still_reprompts(self):
        reg = [self.a.item(), guided.question_item("pair", 1, [self.QA], "要回答嗎？")]
        res, out = self.go("\nBAD VALUE\n\n\n", registry=reg)
        self.assertIn("只能是小寫英數", out)
        self.assertIn("press Enter to use it", out)
        with open(guided.settings_path(self.ws, "key_a")) as f:
            self.assertEqual(json.load(f)["value"], "dflt")
        self.assertTrue(self.exists(self.a))


class ExplicitConsentTest(Base):
    def test_item_and_question_default_to_false(self):
        self.assertFalse(getattr(self.a.item(), "explicit_consent", None) is not False)
        q = guided.Question("qa", "key_a", "p", "h", label)
        self.assertIs(getattr(q, "explicit_consent", None), False)

    def test_plain_item_with_explicit_consent_does_not_take_enter_but_takes_a_typed_y(self):
        f, hard = hard_item()
        res, out = self.go("\n\ny\n\n", registry=[hard])         # 兩次 Enter 被拒、重問；y 同意；最終 Enter
        self.assertEqual(out.count("Please enter y, n or s (Enter is not consent)"), 2)
        self.assertIn("[y/n/s]", out)
        self.assertNotIn("[Y/n/s]", out)
        self.assertTrue(self.exists(f) and res["written"])
        os.remove(os.path.join(self.ws, ".herdr-tracks", f.filename))
        os.remove(init.marker_path(self.ws))
        res, _ = self.go("\n\n", registry=[hard])                 # 只有 Enter 然後 EOF：不寫入
        self.assertFalse(self.exists(f) or res["written"])

    def test_explicit_question_ignores_a_default_even_if_one_is_set_behind_the_validation(self):
        q = guided.Question("risky", "risky_k", "輸入同意詞", "h", lambda v: v.strip() if v.strip() == "iagree" else (_ for _ in ()).throw(ValueError("x")),
                            default="iagree", explicit_consent=True)
        self.assertIsNone(guided.default_for(q, self.ws))
        out = io.StringIO()
        self.assertEqual(guided._ask_one(q, io.StringIO("\n\niagree\n"), out, guided.default_for(q, self.ws)), "iagree")
        self.assertNotIn("press Enter to use it", out.getvalue())
        self.assertEqual(out.getvalue().count("Invalid format"), 2)

    def test_registering_an_explicit_question_with_a_default_is_refused(self):
        q = guided.Question("risky", "risky_k", "p", "h", label, default="dflt", explicit_consent=True)
        with self.assertRaises(init.InitError):
            init.register(guided.question_item("risky-item", 1, [q], "問？"), registry=[])

    def test_sandbox_consent_item_and_question_are_explicit_and_enter_and_y_are_not_consent(self):
        it = [i for i in init.items() if i.name == "sandbox-consent"][0]
        self.assertTrue(getattr(it, "explicit_consent", False))
        self.assertTrue(all(getattr(q, "explicit_consent", False) for q in it.questions))
        miss = dataclasses.replace(it, check=lambda ctx: init.Status("missing", "x"))
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("DOCKER_HOST", None)
        p = mock.patch.object(dockerenv, "default_run", FakeDocker(rootless=False))     # 假 docker：不呼叫真實 docker
        p.start()
        self.addCleanup(p.stop)
        before = snapshot(self.tmp)
        for typed in ("\n", "y\n", "yes\n", "AGREE-NON-ROOTLESS\n"):
            res, _ = self.go(typed + "\n", registry=[miss])
            self.assertFalse(res["written"], repr(typed))
            self.assertFalse(os.path.exists(sandbox.consent_path(self.ws)))
            self.assertEqual(snapshot(self.tmp), before)
        res, _ = self.go(sandbox.PHRASE + "\n\n", registry=[miss])      # 親手輸入同意詞，最終確認 Enter
        self.assertTrue(res["written"])
        self.assertTrue(os.path.exists(sandbox.consent_path(self.ws)))


class TtyOnlyTest(Base):
    def test_enter_is_not_consent_when_the_input_is_not_a_tty(self):
        it = self.a.item()
        for text in ("\n", "\n\n\n"):
            FakeTTY.reads = 0
            self.assertNotEqual(init._choose(it, io.StringIO(text), io.StringIO()), "y")

    def test_non_tty_and_agent_refusals_are_unchanged_and_read_nothing(self):
        before = snapshot(self.tmp)

        class Pipe(io.StringIO):
            def readline(self, *a):
                FakeTTY.reads += 1
                return super().readline(*a)
        FakeTTY.reads = 0
        with self.assertRaises(guided.NotInteractive):
            init.interact(self.ws, Pipe("\n\n\n"), io.StringIO(), home=self.home, registry=[self.a.item()], env={})
        with self.assertRaises(guided.AgentRefused):
            self.go("\n\n\n", env={"HERDR_TRACKS_AGENT": "1"})
        self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
