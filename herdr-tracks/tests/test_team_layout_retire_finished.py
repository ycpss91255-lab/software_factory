import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

PILOT_A = ("tester#2", "tester#3", "builder", "tester#4", "tester#5", "reviewer-spec")
PILOT_A_WRITERS = ("tester#2", "tester#3", "tester#4", "tester#5")
PILOT_B = ("tester#2", "tester#3", "builder", "reviewer-spec", "reviewer-standards", "tester")
PILOT_B_WRITERS = ("tester#2", "tester#3")


class Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.addCleanup(self._d.cleanup)
        self.box = self._d.name

    def ens(self, role, **kw):
        return tl.ensure_slot("i7", role, self.box, run=self.fh, warn=lambda m: None, **kw)

    def ens_key(self, key):
        role, inst = tl.split_key(key)
        return self.ens(role, instance=inst)

    def history(self, keys, width=184, height=54):
        self.fh = FakeHerdr(width=width, height=height)
        self.ens("lead")
        for k in keys:
            self.ens_key(k)
            self.fh.add_agent(f"i7-claude-{k.replace('#', '-')}", self.table()["slots"][k])

    def table(self):
        return tl.load_table(self.box, 7)[0]

    def mark(self, keys):
        t = self.table()
        t["finished"] = list(keys)
        tl.save_table(self.box, 7, t)

    def live(self):
        tid = next(iter(self.fh.tabs))
        return set(self.fh._leaves(self.fh.tabs[tid]["root"]))

    def log(self):
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            return f.read()

    def working(self, key):
        pane = self.table()["slots"][key]
        next(a for a in self.fh.agents if a["pane_id"] == pane)["agent_status"] = "working"
        return pane


class FullRightColumnTest(Base):
    def assert_refusal_preserves_reviewers(self, height, extra, requested):
        roles = ("builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final")
        self.history(roles + extra, height=height)
        self.working("reviewer-spec")
        self.working("reviewer-final")
        tl.mark_finished("i7", self.box, ["reviewer-spec", "reviewer-final"], run=self.fh)
        before = self.table()["slots"]

        with self.assertRaisesRegex(tl.TeamLayoutError, f"{requested} 未建立"):
            self.ens_key(requested)

        self.assertEqual(self.live(), set(before.values()))
        self.assertEqual(self.table()["slots"], before)

    def test_working_final_keeps_finished_left_reviewer_when_right_full(self):
        self.assert_refusal_preserves_reviewers(64, ("tester#2",), "tester#3")

    def test_working_final_keeps_finished_left_reviewer_when_both_full(self):
        self.assert_refusal_preserves_reviewers(48, (), "tester#2")


class ReclaimOnlyUsefulSlotsTest(Base):
    def full_right_column(self):
        self.history(("builder", "tester", "reviewer-spec", "reviewer-standards", "reviewer-final", "tester#2"),
                     height=64)
        return dict(self.table()["slots"])

    def test_retiring_a_writer_leaves_left_reviewer_when_final_is_working(self):
        before = self.full_right_column()
        self.working("reviewer-spec")
        self.working("reviewer-final")
        tl.mark_finished("i7", self.box, ["reviewer-spec", "reviewer-final", "tester#2"], run=self.fh)

        created = self.ens("tester", instance=3)["pane_id"]

        slots = self.table()["slots"]
        self.assertEqual(slots["tester#3"], created)
        self.assertIn(created, self.live())
        self.assertNotIn("tester#2", slots)
        self.assertNotIn(before["tester#2"], self.live())
        for key in ("reviewer-spec", "reviewer-final"):
            self.assertEqual(slots.get(key), before[key])
            self.assertIn(before[key], self.live())

    def test_working_writer_stays_after_shrink(self):
        before = self.full_right_column()
        self.working("tester#2")
        self.fh.h = 48
        tl.mark_finished("i7", self.box, ["tester#2"], run=self.fh)

        with self.assertRaisesRegex(tl.TeamLayoutError, "tester#3 未建立"):
            self.ens("tester", instance=3)

        self.assertIn(before["tester#2"], self.live())
        self.assertEqual(self.table()["slots"], before)
        self.assertEqual(self.live(), set(before.values()))


class PilotHistoryTest(Base):
    def test_pilot_a_reviewer_fits_before_next_right_slot_retires_finished_writers(self):
        self.history(PILOT_A, height=80)
        before = dict(self.table()["slots"])
        self.mark(PILOT_A_WRITERS)
        standards = self.ens("reviewer-standards")["pane_id"]
        self.assertIn(standards, self.live())
        try:
            self.ens("tester")
        except tl.TeamLayoutError as e:
            self.fail(f"tester 應可建立：{e}")
        t = self.table()
        for k in ("lead", "builder", "reviewer-spec"):
            self.assertEqual(t["slots"][k], before[k])
            self.assertIn(before[k], self.live())
        for k in PILOT_A_WRITERS:
            self.assertNotIn(k, t["slots"])
            self.assertNotIn(before[k], self.live())
        self.assertIn("reviewer-standards", t["column"])
        self.assertEqual(t["slots"]["reviewer-standards"], standards)
        self.assertIn(t["slots"]["tester"], self.live())
        self.assertEqual(t.get("finished", []), [])
        for k in PILOT_A_WRITERS:
            self.assertIn(k, self.log())

    def test_pilot_b_184x64_adds_the_next_writer_after_retiring_finished_writers(self):
        self.history(PILOT_B, height=64)
        before = dict(self.table()["slots"])
        self.mark(PILOT_B_WRITERS)
        try:
            self.ens("tester", instance=4)
        except tl.TeamLayoutError as e:
            self.fail(f"tester#4 應可建立：{e}")
        t = self.table()
        self.assertIn(t["slots"]["tester#4"], self.live())
        for k in ("lead", "builder", "reviewer-spec", "reviewer-standards", "tester"):
            self.assertEqual(t["slots"][k], before[k])
        for k in PILOT_B_WRITERS:
            self.assertNotIn(k, t["slots"])
            self.assertNotIn(before[k], self.live())

    def test_bypass_without_finished_marks_pilot_a_is_still_refused(self):
        self.history(PILOT_A, height=80)
        n = len(self.fh.split_calls())
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("tester")
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertEqual(len(self.live()), 7)

    def test_bypass_lead_and_builder_marked_finished_are_never_retired(self):
        self.history(PILOT_A, height=80)
        before = dict(self.table()["slots"])
        self.mark(("lead", "builder"))
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("tester")
        self.assertIn(before["lead"], self.live())
        self.assertIn(before["builder"], self.live())

    def test_bypass_working_finished_agent_is_kept_and_logged(self):
        self.history(PILOT_A, height=80)
        kept = self.working("tester#4")
        self.mark(PILOT_A_WRITERS)
        self.ens("tester")
        self.assertIn(kept, self.live())
        self.assertEqual(self.table()["slots"]["tester#4"], kept)
        self.assertIn("tester#4", self.table().get("finished", []))
        for key in ("tester#2", "tester#3", "tester#5"):
            self.assertNotIn(key, self.table()["slots"])
        self.assertIn("working", self.log())

    def test_bypass_all_finished_agents_working_still_refuses_without_closing(self):
        self.history(PILOT_A, height=80)
        panes = {self.working(k) for k in PILOT_A_WRITERS}
        self.mark(PILOT_A_WRITERS)
        n = len(self.fh.split_calls())
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("tester")
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertLessEqual(panes, self.live())
        self.assertIn("working", self.log())

    def test_blocked_finished_reviewers_are_kept_and_logged(self):
        roles = ("reviewer-spec", "reviewer-final")
        self.history(("builder",) + roles, height=80)
        before = dict(self.table()["slots"])
        for agent in self.fh.agents:
            if agent["pane_id"] in (before[role] for role in roles):
                agent["agent_status"] = "blocked"
        tl.mark_finished("i7", self.box, roles, run=self.fh)
        created = self.ens("tester")["pane_id"]
        self.assertEqual(self.table()["slots"], {**before, "tester": created})
        self.assertEqual(self.live(), {*before.values(), created})
        for role in roles:
            self.assertIn(f"{role}（pane {before[role]}）已完成但 agent 狀態為 blocked", self.log())

    def test_working_slots_stay_while_there_is_room(self):
        self.history(PILOT_A[:3])
        before = dict(self.table()["slots"])
        self.working("tester#2")
        self.working("tester#3")
        self.mark(("tester#2", "tester#3"))
        self.ens("reviewer-spec")
        self.assertIn(before["tester#2"], self.live())
        self.assertIn(before["tester#3"], self.live())


if __name__ == "__main__":
    unittest.main()
