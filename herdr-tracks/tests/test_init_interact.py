"""init 互動模式（#275）：在 TTY 先顯示整份計畫，逐項詢問（y／n／跳過），引導式題目沿用 guided 的驗證與重問，
最後預覽「將寫入的位置與內容」，輸入 y 才寫入並更新 <ws>/.herdr-tracks/init.json；跳過的項目記為 missing。
輸入以假 TTY（isatty 為真的串流）代替；真的 TTY 由 test_init_interact_cli 的 pty 測試涵蓋。"""
import io
import json
import os
import subprocess
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot

import guided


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


QA = guided.Question("qa", "key_a", "問題甲", "說明甲", label, default="dflt")


class Base(WsCase):
    def setUp(self):
        super().setUp()
        self.a, self.b = FakeItem("alpha"), FakeItem("beta")

    def reg(self, guided_item=False):
        r = [self.a.item(), self.b.item()]
        if guided_item:
            r.append(guided.question_item("pair", 1, [QA], "要回答嗎？"))
        return r

    def go(self, text, registry=None, env=None):
        out = io.StringIO()
        res = init.interact(self.ws, FakeTTY(text), out, home=self.home, registry=registry or self.reg(),
                            env={} if env is None else env)
        return res, out.getvalue()

    def marker(self):
        with open(init.marker_path(self.ws), encoding="utf-8") as f:
            return json.load(f)["items"]

    def exists(self, item):
        return os.path.exists(os.path.join(self.ws, ".herdr-tracks", item.filename))


class FlowTest(Base):
    def test_whole_plan_is_shown_before_the_first_question_and_each_item_question_is_asked(self):
        _, out = self.go("y\ny\ny\n")
        self.assertIn("alpha", out)
        first = out.index("[alpha]")                  # 逐項詢問的標頭；整份計畫（列出每個項目）要先於它
        self.assertLess(out.index("alpha v1"), first)
        self.assertLess(out.index("beta v1"), first)
        self.assertIn("[beta] 要建立 beta.txt 嗎？", out)

    def test_preview_of_location_and_content_comes_before_the_consent_and_nothing_is_written_before_it(self):
        _, out = self.go("y\ny\ny\n")
        preview = out.index("Will write:")
        self.assertIn("[alpha] alpha.txt", out[preview:])          # 項目的 check 說明（位置與內容）
        self.assertIn(init.marker_path(self.ws), out[preview:])
        self.assertLess(preview, out.rindex("Write these changes?"))

    def test_yes_to_everything_writes_the_items_and_the_marker(self):
        res, _ = self.go("y\ny\ny\n")
        self.assertTrue(self.exists(self.a) and self.exists(self.b))
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"alpha": "done", "beta": "done"})
        self.assertTrue(res["written"])
        self.assertEqual(res["code"], 0)

    def test_n_and_skip_leave_the_item_missing_without_blocking_the_others(self):
        res, _ = self.go("n\ny\ny\n")
        self.assertFalse(self.exists(self.a))
        self.assertTrue(self.exists(self.b))
        self.assertEqual({k: v["state"] for k, v in self.marker().items()}, {"alpha": "missing", "beta": "done"})
        self.assertEqual(res["skipped"], ["alpha"])
        self.assertEqual(res["code"], 3)
        self.assertEqual(self.go("s\n", registry=[self.a.item()])[0]["skipped"], ["alpha"])

    def test_declining_the_final_consent_writes_nothing(self):
        before = snapshot(self.tmp)
        for ans in ("n\n", "maybe\n", "yes please\n", ""):      # Enter 現在等同 y（#290），見 test_init_enter_default
            res, _ = self.go("y\ny\n" + ans)
            self.assertFalse(res["written"], ans)
            self.assertEqual(snapshot(self.tmp), before, ans)
            self.assertEqual(res["code"], 3)

    def test_skipping_everything_writes_nothing_and_asks_no_consent(self):
        before = snapshot(self.tmp)
        res, out = self.go("s\ns\n")
        self.assertNotIn("Write these changes?", out)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(res["code"], 3)

    def test_invalid_choice_is_asked_again_and_is_not_consent(self):
        res, out = self.go("maybe\ny\ns\ny\n")        # 亂打不算同意，重問；alpha 才回答 y（Enter 等同 y 見 #290）
        self.assertTrue(self.exists(self.a))
        self.assertFalse(self.exists(self.b))
        self.assertIn("Please enter", out)

    def test_eof_skips_the_rest_and_writes_nothing(self):
        before = snapshot(self.tmp)
        res, _ = self.go("y\n")
        self.assertFalse(res["written"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_rerun_is_idempotent_and_asks_nothing(self):
        self.go("y\ny\ny\n")
        before = snapshot(self.tmp)
        FakeTTY.reads = 0
        res, out = self.go("")
        self.assertEqual(FakeTTY.reads, 0)
        self.assertNotIn("Write these changes?", out)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertEqual(res["code"], 0)

    def test_existing_files_are_not_overwritten(self):
        os.makedirs(os.path.join(self.ws, ".herdr-tracks"))
        p = os.path.join(self.ws, ".herdr-tracks", "alpha.txt")
        with open(p, "w") as f:
            f.write("mine")
        res, _ = self.go("y\ny\n")
        with open(p) as f:
            self.assertEqual(f.read(), "mine")

    def test_ws_inside_git_is_refused_before_asking(self):
        repo = os.path.join(self.tmp, "repo")
        subprocess.run(["git", "init", "-q", repo], check=True)
        ws = os.path.join(repo, "demo_ws")
        os.makedirs(ws)
        FakeTTY.reads = 0
        with self.assertRaises(init.UnsafeLocation):
            init.interact(ws, FakeTTY("y\ny\n"), io.StringIO(), home=self.home, registry=self.reg(), env={})
        self.assertEqual(FakeTTY.reads, 0)


class GuidedQuestionsTest(Base):
    def value(self, key):
        with open(guided.settings_path(self.ws, key)) as f:
            return json.load(f)["value"]

    def test_guided_questions_follow_with_validation_default_and_one_consent(self):
        res, out = self.go("y\ny\nBAD VALUE\n\ny\n", registry=self.reg(True))
        self.assertIn("只能是小寫英數", out)               # 驗證失敗只提示並重問
        self.assertEqual(out.count("問題甲"), 1)
        self.assertEqual(self.value("key_a"), "dflt")       # Enter 採用預設（只在 TTY）
        self.assertEqual(out.count("Write these changes?"), 1)
        self.assertEqual(self.marker()["pair"]["state"], "done")

    def test_skipped_guided_question_stays_missing_and_default_is_not_written(self):
        res, _ = self.go("y\ny\n/skip\ny\n", registry=self.reg(True))
        self.assertFalse(os.path.exists(guided.settings_path(self.ws, "key_a")))
        self.assertEqual(res["code"], 3)
        self.assertEqual(self.marker()["pair"]["state"], "missing")
        res, out = self.go("abc\ny\n", registry=self.reg(True))     # 重跑只問還缺的題目
        self.assertNotIn("要建立 alpha.txt", out)
        self.assertEqual(self.value("key_a"), "abc")
        self.assertEqual(res["code"], 0)


class RefusalTest(Base):
    def test_non_tty_input_is_refused_without_reading_or_writing(self):
        before = snapshot(self.tmp)
        FakeTTY.reads = 0

        class Pipe(io.StringIO):
            def readline(self, *a):
                FakeTTY.reads += 1
                return super().readline(*a)
        with self.assertRaises(guided.NotInteractive):
            init.interact(self.ws, Pipe("y\ny\ny\n"), io.StringIO(), home=self.home, registry=self.reg(), env={})
        self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)

    def test_agent_environment_is_refused_even_with_a_tty_and_reads_nothing(self):
        before = snapshot(self.tmp)
        for val in ("1", "true", "yes"):
            FakeTTY.reads = 0
            with self.assertRaises(guided.AgentRefused) as cm:
                self.go("y\ny\ny\n", env={"HERDR_TRACKS_AGENT": val})
            for needle in ("HERDR_TRACKS_AGENT", "user", "init.py --ws"):
                self.assertIn(needle, str(cm.exception))
            self.assertEqual(FakeTTY.reads, 0)
        self.assertEqual(snapshot(self.tmp), before)


if __name__ == "__main__":
    unittest.main()
