import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewFullColumnTest(Base):
    def test_full_right_column_without_finished_slots_refuses_and_keeps_panes(self):
        self.fh = FakeHerdr(width=154, height=48)
        slots = self.team(("builder", "reviewer-spec", "reviewer-standards", "tester", "reviewer-final"))
        before = self.fh.rects(self.tid())[0]
        splits = len(self.fh.split_calls())

        with self.assertRaises(tl.TeamLayoutError):
            self.ens("tester", instance=2)

        self.assertEqual(len(self.fh.split_calls()), splits)
        self.assertEqual(self.fh.rects(self.tid())[0], before)
        self.assertEqual(self.table()["slots"], slots)
