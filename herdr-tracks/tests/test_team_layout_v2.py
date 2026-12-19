import json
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

    def check_legacy_team(self, with_table):
        self.fh = FakeHerdr(width=154, height=48)
        tid, lead = self.fh.add_tab("i7")
        herdr = tl.Herdr(run=self.fh)
        builder = herdr.split(lead, "right", 0.5)
        spec = herdr.split(builder, "down", 1 / 3)
        standards = herdr.split(spec, "down", 0.5)
        slots = {"lead": lead, "builder": builder, "reviewer-spec": spec, "reviewer-standards": standards}
        for role, pane in slots.items():
            self.fh.add_agent("i7-codex-" + role.replace("reviewer-", "review-"), pane)
        if with_table:
            legacy = {"version": 1, "issue": 7, "tab": "i7", "tab_id": tid, "workspace": None,
                      "machine": None, "research": False, "ratio": 0.5, "slots": slots,
                      "column": ["builder", "reviewer-spec", "reviewer-standards"]}
            with open(tl.table_path(self.box, 7), "w", encoding="utf-8") as stream:
                json.dump(legacy, stream)
        self.assertEqual(self.ens("reviewer-spec")["pane_id"], spec)
        self.assertEqual(self.table()["slots"], slots)
        self.assert_layout(slots, ("builder",))

    def test_rerun_converts_version_one_team(self):
        self.check_legacy_team(with_table=True)

    def test_rebuild_from_live_agents_converts_old_layout(self):
        self.check_legacy_team(with_table=False)
