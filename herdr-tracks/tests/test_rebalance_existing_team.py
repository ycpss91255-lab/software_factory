import os
import sys
import tempfile
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

SIX = (("builder", 1), ("tester", 1), ("reviewer-spec", 1), ("reviewer-standards", 1), ("reviewer-final", 1),
       ("tester", 2))


def drive_args(box, **kw):
    a = types.SimpleNamespace(name="i7-codex-tester", kind="codex", use_pane=None, tab="i7", split_in=None,
                              gh_user="u", cwd="/w", workspace=None, model=None, effort=None, box=box, research=False)
    for k, v in kw.items():
        setattr(a, k, v)
    return a


class ExistingTeamRebalanceTest(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.box = self._d.name
        self.fh = FakeHerdr(width=184, height=64)
        lead = tl.ensure_slot("i7", "lead", self.box, run=self.fh)["pane_id"]
        for role, inst in SIX:
            tl.ensure_slot("i7", role, self.box, instance=inst, run=self.fh, warn=lambda m: None)
        tl.Herdr(run=self.fh).resize(lead, "right", 0.25)

    def widths(self):
        t = tl.load_table(self.box, 7)[0]
        r = self.fh.rects(next(iter(self.fh.tabs)))[0]
        return [r[t["slots"][k]]["width"] for k in t["column"]], r[t["slots"]["lead"]]["width"]

    def drive_existing(self, a):
        calls = []
        with mock.patch.object(hd, "agent_status", return_value="idle"), \
                mock.patch.object(hd, "herdr", side_effect=lambda *x, **k: calls.append(x) or {}), \
                mock.patch.object(tl, "subprocess_run", self.fh):
            hd.ensure_agent(a)
        return calls

    def test_existing_agent_in_a_narrow_team_rebalances_the_layout(self):
        self.assertLess(min(self.widths()[0]), 60)
        self.drive_existing(drive_args(self.box))
        workers, lead = self.widths()
        self.assertGreaterEqual(min(workers), 60, workers)
        self.assertGreaterEqual(lead, 40)
        self.assertEqual(lead, 92)
        self.assertEqual(workers, [92] * 6)
        self.assertEqual(tl.load_table(self.box, 7)[0]["ratio"], 0.5)

    def test_bypass_rebalance_never_splits_closes_or_starts_anything(self):
        before = sorted(self.fh._leaves(self.fh.tabs[next(iter(self.fh.tabs))]["root"]))
        n = len(self.fh.calls)
        calls = self.drive_existing(drive_args(self.box))
        new = self.fh.calls[n:]
        self.assertFalse([c for c in new if c[:2] in (["pane", "split"], ["pane", "close"], ["pane", "swap"],
                                                      ["tab", "create"])])
        self.assertTrue([c for c in new if c[:2] == ["pane", "resize"]])
        self.assertFalse([c for c in calls if c[:2] == ("agent", "start")])
        self.assertEqual(sorted(self.fh._leaves(self.fh.tabs[next(iter(self.fh.tabs))]["root"])), before)

    def test_existing_agent_outside_a_team_tab_touches_no_layout(self):
        n = len(self.fh.calls)
        self.drive_existing(drive_args(self.box, tab=None, use_pane="p9"))
        self.assertEqual(self.fh.calls[n:], [])

    def test_missing_layout_table_touches_no_herdr(self):
        with tempfile.TemporaryDirectory() as empty:
            n = len(self.fh.calls)
            self.drive_existing(drive_args(empty))
            self.assertEqual(self.fh.calls[n:], [])


if __name__ == "__main__":
    unittest.main()
