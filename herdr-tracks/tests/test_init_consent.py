"""init 同意才寫（#250）：寫入只能經同意進入；未同意、拒絕、空輸入時呼叫寫入一律被擋、不留任何檔案，
錯誤要附原因與修正範例。強制點：run、apply_item、Context.write_text 三處都檢查。"""
import os
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot

NOT_CONSENT = (None, False, "", "n", "no", "yes", "y", "true", 1, 0, [], "  ")


class ConsentBypassTest(WsCase):
    def setUp(self):
        super().setUp()
        self.fake = FakeItem("a")
        self.reg = []
        init.register(self.fake.item(), registry=self.reg)
        self.before = snapshot(self.tmp)

    def assertNothingWritten(self):
        self.assertEqual(snapshot(self.tmp), self.before)
        self.assertEqual(self.fake.applied, 0)

    def test_run_refuses_every_non_consent_value(self):
        for c in NOT_CONSENT:
            with self.assertRaises(init.ConsentRequired, msg=repr(c)) as cm:
                init.run(self.ws, dry_run=False, consent=c, registry=self.reg, home=self.home)
            self.assertNothingWritten()
            self.assertIn("consent", str(cm.exception))
            self.assertIn("--apply --yes", str(cm.exception))   # 修正範例

    def test_dispatch_refuses_without_consent(self):
        for c in NOT_CONSENT:
            ctx = init.Context(self.ws, self.home, c)
            with self.assertRaises(init.ConsentRequired, msg=repr(c)):
                init.apply_item(self.reg[0], ctx)
            self.assertNothingWritten()

    def test_writer_refuses_without_consent(self):
        target = os.path.join(self.ws, ".herdr-tracks", "x.txt")
        for c in NOT_CONSENT:
            with self.assertRaises(init.ConsentRequired, msg=repr(c)):
                init.Context(self.ws, self.home, c).write_text(target, "x")
            self.assertNothingWritten()

    def test_item_that_calls_writer_itself_is_still_blocked(self):
        sneaky = init.Item("sneaky", 1, lambda c: init.Status("missing"), "q?",
                           lambda c: c.write_text(os.path.join(c.ws, "evil.txt"), "x"))
        with self.assertRaises(init.ConsentRequired):
            init.apply_item(sneaky, init.Context(self.ws, self.home, None))
        self.assertNothingWritten()


class ApplyTest(WsCase):
    def test_consent_applies_only_missing_items_and_rechecks(self):
        a, b, c = FakeItem("a"), FakeItem("b"), FakeItem("c", conflict=True)
        reg = []
        for f in (a, b, c):
            init.register(f.item(), registry=reg)
        plan = init.run(self.ws, dry_run=False, consent=True, registry=reg, home=self.home)
        self.assertTrue(plan["applied"])
        self.assertEqual((a.applied, b.applied, c.applied), (1, 1, 0))
        self.assertEqual([(i["name"], i["state"], i["action"]) for i in plan["items"]],
                         [("a", "done", "applied"), ("b", "done", "applied"), ("c", "conflict", "manual")])
        self.assertTrue(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "a.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.ws, ".herdr-tracks", "c.txt")))

    def test_second_run_applies_nothing(self):
        a = FakeItem("a")
        reg = []
        init.register(a.item(), registry=reg)
        init.run(self.ws, dry_run=False, consent=True, registry=reg, home=self.home)
        plan = init.run(self.ws, dry_run=False, consent=True, registry=reg, home=self.home)
        self.assertEqual(a.applied, 1)
        self.assertEqual(plan["items"][0]["action"], "skip")

    def test_existing_file_is_never_overwritten_by_writer(self):
        target = os.path.join(self.ws, ".herdr-tracks", "keep.txt")
        os.makedirs(os.path.dirname(target))
        with open(target, "w", encoding="utf-8") as f:
            f.write("使用者的內容")
        with self.assertRaises(init.InitError):
            init.Context(self.ws, self.home, True).write_text(target, "覆蓋")
        with open(target, encoding="utf-8") as f:
            self.assertEqual(f.read(), "使用者的內容")

    def test_failing_item_is_reported_and_others_continue(self):
        def boom(ctx):
            raise RuntimeError("寫不進去")
        reg = []
        init.register(init.Item("bad", 1, lambda c: init.Status("missing"), "q?", boom), registry=reg)
        good = FakeItem("good")
        init.register(good.item(), registry=reg)
        plan = init.run(self.ws, dry_run=False, consent=True, registry=reg, home=self.home)
        bad, ok = plan["items"]
        self.assertEqual((bad["action"], bad["state"]), ("failed", "missing"))
        self.assertIn("寫不進去", bad["detail"])
        self.assertEqual((ok["action"], ok["state"]), ("applied", "done"))
        self.assertTrue(plan["failed"])


if __name__ == "__main__":
    unittest.main()
