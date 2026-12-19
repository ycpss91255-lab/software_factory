import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewLayoutTest(Base):
    def assert_layout(self, slots, right):
        rects = self.fh.rects(self.tid())[0]
        left = ("lead", "reviewer-spec", "reviewer-standards")
        self.assertEqual(set(slots), set(left + right))
        self.assertCountEqual(rects.keys(), slots.values())
        half = self.fh.w // 2
        for x, roles in ((0, left), (half, right)):
            panes = [rects[slots[role]] for role in roles]
            self.assertEqual([p["y"] for p in panes], sorted(p["y"] for p in panes))
            for pane in panes:
                self.assertEqual(pane["x"], x)
                self.assertEqual(pane["width"], half)
                self.assertGreaterEqual(pane["height"], 16)

    def check_review(self, width):
        self.fh = FakeHerdr(width=width, height=48)
        slots = self.team(("builder", "reviewer-spec", "reviewer-standards", "tester", "reviewer-final"))
        self.assert_layout(slots, ("builder", "tester", "reviewer-final"))
        self.assertEqual(self.table()["slots"], slots)

    def test_review_fits_two_equal_columns_at_154(self):
        self.check_review(154)

    def test_review_fits_two_equal_columns_at_124(self):
        self.check_review(124)
