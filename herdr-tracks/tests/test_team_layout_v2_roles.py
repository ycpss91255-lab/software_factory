import os
import sys

sys.path.insert(0, os.path.dirname(__file__))
from test_team_layout import Base, FakeHerdr, tl  # noqa: E402


class ReviewRolesTest(Base):
    def column(self, slots, x):
        rects = self.fh.rects(self.tid())[0]
        panes = [(rects[pane]["y"], role) for role, pane in slots.items() if rects[pane]["x"] == x]
        return [role for _, role in sorted(panes)]

    def test_researcher_stays_on_right_above_builder_with_reviewers_left(self):
        self.fh = FakeHerdr(width=154, height=48)
        slots = self.team(("researcher", "builder", "reviewer-spec", "reviewer-standards"), research=True)
        self.assertEqual(self.column(slots, 0), ["lead", "reviewer-spec", "reviewer-standards"])
        self.assertEqual(self.column(slots, 77), ["researcher", "builder"])

    def test_retired_reviewer_returns_between_lead_and_other_reviewer(self):
        self.fh = FakeHerdr(width=154, height=48)
        slots = self.team(("builder", "reviewer-spec", "reviewer-standards"))
        self.assertTrue(tl.retire_slot("i7", "reviewer-spec", self.box, run=self.fh))
        slots.pop("reviewer-spec")
        self.assertEqual(self.column(slots, 0), ["lead", "reviewer-standards"])
        new = self.ens("reviewer-spec")
        self.assertTrue(new["created"])
        slots["reviewer-spec"] = new["pane_id"]
        self.assertEqual(self.column(slots, 0), ["lead", "reviewer-spec", "reviewer-standards"])
        self.assertEqual(self.column(slots, 77), ["builder"])
