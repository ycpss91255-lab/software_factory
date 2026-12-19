import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewCapacityTest(Base):

    def test_width_120_reports_insufficient_space(self):
        self.fh = FakeHerdr(width=120, height=48)
        self.ens("lead")
        with self.assertRaises(tl.TeamLayoutError) as error:
            self.ens("builder")
        self.assertIn("120", str(error.exception))
        self.assertEqual(self.fh.split_calls(), [])
        self.assertNotIn("builder", self.table()["slots"])

    def test_height_47_cannot_stack_three_left_panes(self):
        self.fh = FakeHerdr(width=240, height=47)
        slots = self.team(("builder", "reviewer-spec"))
        before = self.fh.rects(self.tid())[0]
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("reviewer-standards")
        self.assertEqual(self.table()["slots"], slots)
        self.assertEqual(self.fh.rects(self.tid())[0], before)
