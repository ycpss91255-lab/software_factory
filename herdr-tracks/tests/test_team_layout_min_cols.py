import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

WORKERS = ("builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final")
SIX = WORKERS + ("tester#2",)


class Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.box = self._d.name

    def ens(self, role, **kw):
        return tl.ensure_slot("i7", role, self.box, run=self.fh, warn=lambda m: None, **kw)

    def grow(self, width, height, roles, **kw):
        self.fh = FakeHerdr(width=width, height=height)
        self.ens("lead", **kw)
        for r in roles:
            role, _, inst = r.partition("#")
            try:
                self.ens(role, instance=int(inst or 1), **kw)
            except tl.TeamLayoutError as e:
                self.fail(f"{r} 應可建立：{e}")

    def assert_refused(self, role, reason="欄寬", **kw):
        n = len(self.fh.split_calls())
        with self.assertRaises(tl.TeamLayoutError) as cm:
            self.ens(role, **kw)
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertNotIn(tl.slot_key(role, kw.get("instance", 1)), tl.load_table(self.box, 7)[0]["slots"])
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            self.assertIn(reason, f.read())
        return str(cm.exception)

    def worker_widths(self):
        t = tl.load_table(self.box, 7)[0]
        tid = next(iter(self.fh.tabs))
        r = self.fh.rects(tid)[0]
        return [r[t["slots"][k]]["width"] for k in t["column"]]


class MinColsTest(Base):
    def test_two_equal_columns_require_at_least_124_even_at_height_54(self):
        for width in (120, 123):
            with self.subTest(width=width), tempfile.TemporaryDirectory() as box:
                self.box = box
                self.grow(width, 54, ())
                self.assertIn(str(width), self.assert_refused("builder"))
        self.box = self._d.name
        self.grow(124, 54, ("builder",))
        self.assertEqual(self.worker_widths(), [62])
        rects = self.fh.rects(next(iter(self.fh.tabs)))[0]
        self.assertEqual(sorted((p["x"], p["width"]) for p in rects.values()), [(0, 62), (62, 62)])

    def test_bypass_single_column_one_below_the_limit_with_the_minimum_lead_is_refused(self):
        self.grow(101, 54, ())
        msg = self.assert_refused("builder")
        self.assertIn("101", msg)

    def test_two_columns_at_the_limit_are_split(self):
        self.grow(240, 54, WORKERS[:4])
        self.assertEqual(len(self.worker_widths()), 4)
        self.assertGreaterEqual(min(self.worker_widths()), 60)

    def test_wide_tab_cannot_add_a_third_column_when_right_is_full(self):
        self.grow(226, 64, SIX)
        self.assert_refused("tester", instance=3, reason="tester#3")
        self.assertEqual(len(self.worker_widths()), 6)

    def test_pilot_b_184_wide_seventh_worker_is_refused_at_capacity(self):
        self.grow(184, 64, SIX)
        msg = self.assert_refused("tester", instance=3, reason="tester#3")
        self.assertIn("184", msg)

    def test_smaller_lead_ratio_makes_room(self):
        self.grow(184, 54, WORKERS, ratio=0.3)
        self.assertEqual(len(self.worker_widths()), 5)
        self.assertGreaterEqual(min(self.worker_widths()), 60)


class EqualColumnTest(Base):
    def lead_width(self):
        t = tl.load_table(self.box, 7)[0]
        tid = next(iter(self.fh.tabs))
        return self.fh.rects(tid)[0][t["slots"]["lead"]]["width"]

    def test_184x64_six_workers_fit_without_shrinking_lead(self):
        self.grow(184, 64, SIX)
        self.assertEqual(len(self.worker_widths()), 6)
        self.assertGreaterEqual(min(self.worker_widths()), 60, self.worker_widths())
        self.assertGreaterEqual(self.lead_width(), 40)
        self.assertEqual(self.lead_width(), 92)
        self.assertEqual(self.worker_widths(), [92] * 6)

    def test_seven_workers_fit_in_two_columns_at_height_80(self):
        self.grow(227, 80, SIX + ("tester#3",))
        self.assertEqual(len(self.worker_widths()), 7)
        self.assertTrue(all(w in (113, 114) for w in self.worker_widths()))
        self.assertGreaterEqual(min(self.worker_widths()), 60, self.worker_widths())
        self.assertGreaterEqual(self.lead_width(), 40)

    def test_width_118_refuses_instead_of_shrinking_lead(self):
        self.grow(118, 54, ())
        self.assertIn("118", self.assert_refused("builder"))
        self.assertEqual(self.lead_width(), 118)
        self.assertEqual(self.worker_widths(), [])

    def test_lead_and_workers_share_width_even_at_capacity(self):
        for width in range(150, 250, 3):
            with self.subTest(width=width):
                self.setUp()
                self.fh = FakeHerdr(width=width, height=54)
                self.ens("lead")
                for r in SIX + ("tester#3",):
                    role, _, inst = r.partition("#")
                    try:
                        self.ens(role, instance=int(inst or 1))
                    except tl.TeamLayoutError:
                        break
                self.assertEqual(len(self.worker_widths()), 5)
                self.assertLessEqual(abs(2 * self.lead_width() - width), 1)
                self.assertTrue(all(abs(2 * w - width) <= 1 for w in self.worker_widths()))
                self.assertGreaterEqual(self.lead_width(), 40)
                self.assertGreaterEqual(min(self.worker_widths()), 60, self.worker_widths())

    def grow_narrow_team(self):
        self.grow(184, 64, SIX)
        table = tl.load_table(self.box, 7)[0]
        tl.Herdr(run=self.fh).resize(table["slots"]["lead"], "right", 0.25)
        self.assertLess(min(self.worker_widths()), 60)

    def test_existing_narrow_team_is_rebalanced_on_the_next_ensure(self):
        self.grow_narrow_team()
        r = self.ens("builder")
        self.assertFalse(r["created"])
        self.assertEqual(self.worker_widths(), [92] * 6)
        self.assertGreaterEqual(min(self.worker_widths()), 60, self.worker_widths())
        self.assertGreaterEqual(self.lead_width(), 40)

    def test_restarted_slot_in_a_narrow_team_is_rebalanced(self):
        self.grow_narrow_team()
        tl.retire_slot("i7", "reviewer-spec", self.box, run=self.fh)
        try:
            self.ens("reviewer-spec")
        except tl.TeamLayoutError as e:
            self.fail(f"重啟的 reviewer-spec 應可建立：{e}")
        self.assertGreaterEqual(min(self.worker_widths()), 60, self.worker_widths())
        self.assertEqual(self.worker_widths(), [92] * 6)


if __name__ == "__main__":
    unittest.main()
