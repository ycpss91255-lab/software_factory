import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewRebuildTest(Base):
    def test_reviewer_returns_to_left_column_after_table_is_lost(self):
        self.fh = FakeHerdr(width=154, height=48)
        tid, lead = self.fh.add_tab("i7")
        herdr = tl.Herdr(run=self.fh)
        builder = herdr.split(lead, "right", 0.5)
        spec = herdr.split(lead, "down", 1 / 3)
        standards = herdr.split(spec, "down", 0.5)
        tester = herdr.split(builder, "down", 0.5)
        slots = {"lead": lead, "builder": builder, "tester": tester,
                 "reviewer-spec": spec, "reviewer-standards": standards}
        for role, pane in slots.items():
            self.fh.add_agent("i7-codex-" + role.replace("reviewer-", "review-"), pane)
        self.fh.kill_pane(spec)

        new = self.ens("reviewer-spec")

        self.assertTrue(new["created"])
        slots["reviewer-spec"] = new["pane_id"]
        self.assertEqual(self.table()["slots"], slots)
        rects = self.fh.rects(tid)[0]
        self.assertCountEqual(rects, slots.values())
        for x, roles in ((0, ("lead", "reviewer-spec", "reviewer-standards")),
                         (77, ("builder", "tester"))):
            column = sorted((p for p in rects if rects[p]["x"] == x), key=lambda p: rects[p]["y"])
            self.assertEqual(column, [slots[role] for role in roles])
            for pane in column:
                self.assertEqual(rects[pane]["width"], 77)
                self.assertGreaterEqual(rects[pane]["height"], 16)
