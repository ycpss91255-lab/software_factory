import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewOverflowTest(Base):
    def test_finished_writer_is_closed_only_when_final_reviewer_needs_its_room(self):
        self.fh = FakeHerdr(width=154, height=48)
        slots = self.team(())
        writer = self.ens("tester", instance=2)["pane_id"]
        self.assertEqual(self.fh.rects(self.tid())[0][writer]["x"], 77)
        for role in ("builder", "reviewer-spec", "reviewer-standards"):
            slots[role] = self.ens(role)["pane_id"]
        tl.mark_finished("i7", self.box, ["tester#2"], run=self.fh)
        slots["tester"] = self.ens("tester")["pane_id"]
        self.assertIn(writer, self.fh.rects(self.tid())[0])

        slots["reviewer-final"] = self.ens("reviewer-final")["pane_id"]

        rects = self.fh.rects(self.tid())[0]
        self.assertNotIn(writer, rects)
        self.assertCountEqual(rects, slots.values())
        self.assertEqual(self.table()["slots"], slots)
        for x, roles in ((0, ("lead", "reviewer-spec", "reviewer-standards")),
                         (77, ("builder", "tester", "reviewer-final"))):
            column = sorted((p for p in rects if rects[p]["x"] == x), key=lambda p: rects[p]["y"])
            self.assertEqual(column, [slots[role] for role in roles])
            for pane in column:
                self.assertEqual(rects[pane]["width"], 77)
                self.assertGreaterEqual(rects[pane]["height"], 16)
