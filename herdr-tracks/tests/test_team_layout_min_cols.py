import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

WORKERS = ("builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final")


class MinColsTest(unittest.TestCase):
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
            self.ens(r, **kw)

    def assert_refused(self, role, **kw):
        n = len(self.fh.split_calls())
        with self.assertRaises(tl.TeamLayoutError) as cm:
            self.ens(role, **kw)
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertNotIn(role, tl.load_table(self.box, 7)[0]["slots"])
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            self.assertIn("欄寬", f.read())
        return str(cm.exception)

    def worker_widths(self):
        t = tl.load_table(self.box, 7)[0]
        tid = next(iter(self.fh.tabs))
        r = self.fh.rects(tid)[0]
        return [r[t["slots"][k]]["width"] for k in t["column"]]

    def test_single_column_at_the_limit_is_split(self):
        self.grow(120, 54, ("builder",))
        self.assertGreaterEqual(min(self.worker_widths()), 60)

    def test_bypass_single_column_one_below_the_limit_is_refused(self):
        self.grow(118, 54, ())
        msg = self.assert_refused("builder")
        self.assertIn("59", msg)

    def test_two_columns_at_the_limit_are_split(self):
        self.grow(240, 54, WORKERS[:4])
        self.assertEqual(len(self.worker_widths()), 4)
        self.assertGreaterEqual(min(self.worker_widths()), 60)

    def test_bypass_two_columns_one_below_the_limit_is_refused(self):
        self.grow(238, 54, WORKERS[:3])
        self.assert_refused("reviewer-standards")
        self.assertEqual(len(self.worker_widths()), 3)

    def test_pilot_b_46_column_workers_are_refused(self):
        self.grow(184, 54, WORKERS[:3])
        msg = self.assert_refused("reviewer-standards")
        self.assertIn("46", msg)

    def test_smaller_lead_ratio_makes_room(self):
        self.grow(184, 54, WORKERS, ratio=0.3)
        self.assertEqual(len(self.worker_widths()), 5)
        self.assertGreaterEqual(min(self.worker_widths()), 60)


if __name__ == "__main__":
    unittest.main()
