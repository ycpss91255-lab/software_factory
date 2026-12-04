"""init 項目註冊表（#250）：每項有檢查函式、引導問題、寫入動作、版本號；註冊規則、順序與 dry-run 計畫。"""
import os
import unittest

from init_helpers import FakeItem, WsCase, init, snapshot


def noop(ctx):
    return init.Status("done")


class RegisterTest(unittest.TestCase):
    def mk(self, **kw):
        base = dict(name="x", version=1, check=noop, question="q?", apply=noop)
        base.update(kw)
        return init.Item(**base)

    def test_register_keeps_order_and_returns_copy(self):
        reg = []
        for n in ("b", "a", "c"):
            init.register(self.mk(name=n), registry=reg)
        self.assertEqual([i.name for i in init.items(registry=reg)], ["b", "a", "c"])
        init.items(registry=reg).clear()
        self.assertEqual(len(init.items(registry=reg)), 3)

    def test_duplicate_name_rejected(self):
        reg = []
        init.register(self.mk(), registry=reg)
        with self.assertRaises(init.InitError) as cm:
            init.register(self.mk(), registry=reg)
        self.assertIn("x", str(cm.exception))
        self.assertEqual(len(reg), 1)

    def test_incomplete_item_rejected(self):
        for kw in (dict(name=""), dict(name="Bad Name"), dict(version=0), dict(version="1"), dict(version=True),
                   dict(check=None), dict(apply="nope"), dict(question="")):
            with self.assertRaises(init.InitError, msg=str(kw)):
                init.register(self.mk(**kw), registry=[])


class DryRunPlanTest(WsCase):
    def test_dry_run_lists_every_item_with_state_and_writes_nothing(self):
        a, b, c = FakeItem("a"), FakeItem("b"), FakeItem("c", conflict=True)
        reg = []
        for f in (a, b, c):
            init.register(f.item(), registry=reg)
        before = snapshot(self.tmp)
        plan = init.run(self.ws, registry=reg, home=self.home)
        self.assertEqual(snapshot(self.tmp), before)
        self.assertFalse(plan["applied"])
        self.assertEqual([(i["name"], i["state"]) for i in plan["items"]],
                         [("a", "missing"), ("b", "missing"), ("c", "conflict")])
        self.assertEqual((a.applied, b.applied, c.applied), (0, 0, 0))
        self.assertEqual(plan["items"][2]["diff"], "- a\n+ b")
        self.assertEqual(plan["items"][0]["question"], "要建立 a.txt 嗎？")

    def test_dry_run_is_the_default(self):
        reg = []
        init.register(FakeItem("a").item(), registry=reg)
        before = snapshot(self.tmp)
        plan = init.run(self.ws, registry=reg)
        self.assertFalse(plan["applied"])
        self.assertEqual(snapshot(self.tmp), before)

    def test_consent_does_not_turn_dry_run_into_a_write(self):
        reg = []
        init.register(FakeItem("a").item(), registry=reg)
        before = snapshot(self.tmp)
        init.run(self.ws, dry_run=True, consent=True, registry=reg)
        self.assertEqual(snapshot(self.tmp), before)

    def test_check_that_raises_is_reported_as_conflict_not_done(self):
        def boom(ctx):
            raise RuntimeError("壞掉")
        reg = []
        init.register(init.Item("boom", 1, boom, "q?", noop), registry=reg)
        plan = init.run(self.ws, registry=reg)
        self.assertEqual(plan["items"][0]["state"], "conflict")
        self.assertIn("壞掉", plan["items"][0]["detail"])

    def test_check_returning_unknown_state_is_not_done(self):
        reg = []
        init.register(init.Item("odd", 1, lambda c: init.Status("ok"), "q?", noop), registry=reg)
        self.assertEqual(init.run(self.ws, registry=reg)["items"][0]["state"], "conflict")

    def test_only_selects_items_and_unknown_name_is_an_error(self):
        reg = []
        for n in ("a", "b"):
            init.register(FakeItem(n).item(), registry=reg)
        plan = init.run(self.ws, registry=reg, only=["b"])
        self.assertEqual([i["name"] for i in plan["items"]], ["b"])
        with self.assertRaises(init.InitError):
            init.run(self.ws, registry=reg, only=["zzz"])

    def test_missing_ws_is_an_error_and_not_created(self):
        with self.assertRaises(init.InitError):
            init.run(os.path.join(self.tmp, "nope_ws"), registry=[])
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "nope_ws")))


if __name__ == "__main__":
    unittest.main()
