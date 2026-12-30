import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

RIGHT = ("builder", "tester", "reviewer-spec", "reviewer-standards")


class Base(unittest.TestCase):
    def setUp(self):
        self._d = tempfile.TemporaryDirectory()
        self.box = self._d.name
        self.fh = FakeHerdr()
        self.warns = []

    def tearDown(self):
        self._d.cleanup()

    def ens(self, role, tab="i7", **kw):
        kw.setdefault("warn", self.warns.append)
        return tl.ensure_slot(tab, role, self.box, run=self.fh, **kw)

    def team(self, roles=RIGHT, **kw):
        out = {"lead": self.ens("lead", **kw)["pane_id"]}
        for r in roles:
            out[r] = self.ens(r, **kw)["pane_id"]
        return out

    def table(self, n=7):
        with open(tl.table_path(self.box, n), encoding="utf-8") as f:
            return json.load(f)

    def tid(self, label="i7"):
        return next(t for t, v in self.fh.tabs.items() if v["label"] == label)

    def order_by_y(self, tid):
        r = self.fh.rects(tid)[0]
        return sorted((p for p in r if r[p]["x"] > 0), key=lambda p: r[p]["y"])

    def assert_review_columns(self, slots, extras=()):
        rects = self.fh.rects(self.tid())[0]
        self.assertCountEqual(rects, slots.values())
        half = self.fh.w // 2
        for x, roles in ((0, ("lead", "reviewer-spec", "reviewer-standards")),
                         (half, ("builder", "tester") + extras)):
            column = sorted((p for p in rects if rects[p]["x"] == x), key=lambda p: rects[p]["y"])
            self.assertEqual(column, [slots[role] for role in roles])
            for pane in column:
                self.assertEqual(rects[pane]["width"], half)
                self.assertGreaterEqual(rects[pane]["height"], 16)


class PureTest(unittest.TestCase):
    def test_issue_of_label(self):
        self.assertEqual(tl.issue_of_label("i31"), 31)
        self.assertEqual(tl.issue_of_label("\U000f0eb5 i31"), 31)
        for bad in ("seggpt", "worktool", "i", "i3x", "xi3", "", None):
            self.assertIsNone(tl.issue_of_label(bad))

    def test_plan_insert_keeps_canonical_order(self):
        self.assertEqual(tl.plan_insert([], "builder"), 0)
        self.assertEqual(tl.plan_insert(["builder"], "tester"), 1)
        self.assertEqual(tl.plan_insert(["builder", "reviewer-spec"], "tester"), 1)
        self.assertEqual(tl.plan_insert(["tester"], "builder"), 0)
        self.assertEqual(tl.plan_insert(["builder", "tester"], "researcher"), 0)

    def test_extra_instances_append_at_bottom(self):
        col = ["builder", "tester", "reviewer-standards"]
        self.assertEqual(tl.plan_insert(col, "tester#2"), 3)
        self.assertEqual(tl.plan_insert(col + ["tester#2"], "builder#2"), 4)
        self.assertEqual(tl.plan_insert(["builder", "tester#2"], "tester"), 1)

    def test_border_targets_equal_split(self):
        self.assertEqual(tl.border_targets(0, 60, 4), [15, 30, 45])
        self.assertEqual(tl.border_targets(0, 60, 1), [])

    def test_bad_role(self):
        with self.assertRaises(tl.TeamLayoutError):
            tl.slot_key("designer")


class SplitOrderTest(Base):
    def test_lead_is_root_pane_of_new_i_tab(self):
        r = self.ens("lead")
        self.assertTrue(r["created"])
        self.assertEqual(self.fh.split_calls(), [])
        tab_create = [c for c in self.fh.calls if c[:2] == ["tab", "create"]][0]
        self.assertIn("--no-focus", tab_create)
        self.assertEqual(tab_create[tab_create.index("--label") + 1], "i7")
        self.assertEqual(self.table()["slots"]["lead"], r["pane_id"])

    def test_first_right_pane_splits_lead_right_with_ratio(self):
        lead = self.ens("lead")["pane_id"]
        self.ens("builder", ratio=0.4)
        c = self.fh.split_calls()[0]
        self.assertEqual(c[c.index("--pane") + 1], lead)
        self.assertEqual(c[c.index("--direction") + 1], "right")
        self.assertAlmostEqual(float(c[c.index("--ratio") + 1]), 0.4)

    def test_default_ratio_is_half(self):
        self.ens("lead")
        self.ens("builder")
        c = self.fh.split_calls()[0]
        self.assertAlmostEqual(float(c[c.index("--ratio") + 1]), 0.5)

    def test_each_next_role_splits_previous_pane_in_its_column(self):
        p = self.team()
        calls = self.fh.split_calls()
        self.assertEqual(len(calls), 4)
        parents = ("lead", "builder", "lead", "reviewer-spec")
        for c, role, parent in zip(calls, RIGHT, parents):
            self.assertEqual(c[c.index("--pane") + 1], p[parent])
            self.assertEqual(c[c.index("--direction") + 1], "right" if role == "builder" else "down")
        self.assert_review_columns(p)

    def test_all_splits_no_focus(self):
        self.team()
        for c in self.fh.split_calls():
            self.assertIn("--no-focus", c)

    def test_cwd_and_env_passed(self):
        self.ens("lead")
        self.ens("builder", cwd="/w", env=["A=1"])
        c = self.fh.split_calls()[0]
        self.assertEqual(c[c.index("--cwd") + 1], "/w")
        self.assertEqual(c[c.index("--env") + 1], "A=1")

    def test_layout_reviewers_below_lead_builder_above_tester_on_right(self):
        self.assert_review_columns(self.team())

    def test_heights_roughly_equal(self):
        p = self.team()
        for roles in (("lead", "reviewer-spec", "reviewer-standards"), ("builder", "tester")):
            hs = self.fh.heights(self.tid(), [p[x] for x in roles])
            self.assertLessEqual(max(hs) - min(hs), 2, hs)
        self.assert_review_columns(p)

    def test_missing_middle_roles_keep_relative_order(self):
        lead = self.ens("lead")["pane_id"]
        a = self.ens("reviewer-standards")["pane_id"]
        b = self.ens("builder")["pane_id"]
        c = self.ens("reviewer-spec")["pane_id"]
        rects = self.fh.rects(self.tid())[0]
        left = sorted((q for q in rects if rects[q]["x"] == 0), key=lambda q: rects[q]["y"])
        self.assertEqual(left, [lead, c, a])
        self.assertEqual(self.order_by_y(self.tid()), [b])
        self.assertEqual(self.table()["column"], ["builder", "reviewer-spec", "reviewer-standards"])

    def test_right_side_fits_extra_instances_up_to_capacity(self):
        self.fh = FakeHerdr(width=400, height=64)
        p = self.team()
        extras = [self.ens("tester", instance=i)["pane_id"] for i in (2, 3)]
        order = self.order_by_y(self.tid())
        self.assertEqual(order, [p["builder"], p["tester"]] + extras)
        p.update(zip(("tester#2", "tester#3"), extras))
        self.assert_review_columns(p, ("tester#2", "tester#3"))
        self.assertEqual(self.table()["column"][-2:], ["tester#2", "tester#3"])
        hs = self.fh.heights(self.tid(), order)
        self.assertLessEqual(max(hs) - min(hs), 2, hs)

    def test_extra_instance_does_not_move_existing_panes(self):
        self.fh = FakeHerdr(width=400, height=64)
        p = self.team()
        before = {x: self.fh.rects(self.tid())[0][p[x]]["y"] for x in RIGHT}
        p["tester#2"] = self.ens("tester", instance=2)["pane_id"]
        self.assert_review_columns(p, ("tester#2",))
        self.assertEqual(self.table()["slots"], p)
        for role in ("reviewer-spec", "reviewer-standards"):
            self.assertEqual(self.fh.rects(self.tid())[0][p[role]]["y"], before[role])
        self.assertEqual(self.table()["slots"]["tester"], p["tester"])
        self.assertTrue(all(isinstance(v, int) for v in before.values()))

    def test_many_panes_warn_but_still_created(self):
        self.fh = FakeHerdr(width=400, height=112)
        self.ens("lead")
        for r in RIGHT:
            self.ens(r)
        for i in range(2, 6):
            self.ens("tester", instance=i, warn_panes=8)
        self.assertEqual(len(self.table()["column"]), 8)
        self.assertEqual(self.warns, [])
        r = self.ens("tester", instance=6, warn_panes=8)
        self.assertTrue(r["created"])
        self.assertEqual(len(self.warns), 1)
        self.assertIn("9", self.warns[0])
        self.assertEqual(len(self.table()["column"]), 9)
        self.assertEqual(len(self.order_by_y(self.tid())), 7)

    def test_warn_threshold_configurable(self):
        self.ens("lead")
        self.ens("builder", warn_panes=1)
        self.assertEqual(self.warns, [])
        self.ens("tester", warn_panes=1)
        self.assertEqual(len(self.warns), 1)


class MinRowsTest(Base):
    def workers(self, p):
        return [p[k] for k in p if k != "lead"]

    def pilot8(self, height=54, width=960, extra=()):
        self.fh = FakeHerdr(width=width, height=height)
        p = self.team()
        for role, inst in (("tester", 2),) + tuple(extra):
            p[f"{role}#{inst}" if inst > 1 else role] = self.ens(role, instance=inst)["pane_id"]
        return p

    def test_pilot8_five_workers_in_54_rows_each_at_least_16_rows(self):
        p = self.pilot8()
        hs = self.fh.heights(self.tid(), self.workers(p))
        self.assertGreaterEqual(min(hs), 16, hs)
        self.assert_review_columns(p, ("tester#2",))

    def test_more_workers_still_at_least_16_rows(self):
        p = self.pilot8(height=80, extra=(("reviewer-final", 1), ("tester", 3)))
        hs = self.fh.heights(self.tid(), self.workers(p))
        self.assertEqual(len(hs), 7)
        self.assertGreaterEqual(min(hs), 16, hs)
        self.assert_review_columns(p, ("reviewer-final", "tester#2", "tester#3"))

    def test_five_workers_share_two_equal_columns_with_lead(self):
        p = self.pilot8()
        r = self.fh.rects(self.tid())[0]
        self.assert_review_columns(p, ("tester#2",))
        self.assertEqual(r[p["lead"]]["y"], 0)
        for x in (0, 480):
            heights = [pane["height"] for pane in r.values() if pane["x"] == x]
            self.assertEqual(sum(heights), 54)
            self.assertLessEqual(max(heights) - min(heights), 2)

    def test_overflow_reading_order_follows_column_order(self):
        p = self.pilot8()
        self.assert_review_columns(p, ("tester#2",))
        self.assertEqual(self.table()["slots"], p)
        self.assertEqual(self.table()["column"], list(RIGHT) + ["tester#2"])

    def test_overflow_restart_returns_to_same_place(self):
        p = self.pilot8()
        before = self.fh.rects(self.tid())[0]
        spots = {k: before[q] for k, q in p.items()}
        tl.retire_slot("i7", "reviewer-spec", self.box, run=self.fh)
        new = self.ens("reviewer-spec")["pane_id"]
        after = self.fh.rects(self.tid())[0]
        self.assertEqual(after[new], spots["reviewer-spec"])
        self.assertEqual(after[new]["x"], 0)
        for k, q in p.items():
            if k != "reviewer-spec":
                self.assertEqual(after[q], spots[k], k)

    def fill_to_capacity(self, height):
        self.fh = FakeHerdr(width=960, height=height)
        if height < 48:
            self.ens("lead")
            with self.assertRaises(tl.TeamLayoutError):
                for role in ("builder", "reviewer-spec", "reviewer-standards"):
                    self.ens(role)
            return self.table()["slots"]
        p = self.team(RIGHT + ("reviewer-final",))
        for instance in range(2, height // 16 - 1):
            p[f"tester#{instance}"] = self.ens("tester", instance=instance)["pane_id"]
        self.assertEqual(len(self.order_by_y(self.tid())), height // 16)
        return p

    def test_capacity_boundary_heights_refuse_overflow_without_splitting(self):
        for height in range(16, 121):
            self._d.cleanup()
            self._d = tempfile.TemporaryDirectory()
            self.box = self._d.name
            p = self.fill_to_capacity(height)
            before = self.fh.rects(self.tid())[0]
            self.assertCountEqual(before, p.values())
            self.assertGreaterEqual(min(r["height"] for r in before.values()), 16, height)
            n = len(self.fh.split_calls())
            with self.assertRaises(tl.TeamLayoutError):
                if height < 48:
                    missing = next(k for k in ("builder", "reviewer-spec", "reviewer-standards") if k not in p)
                    self.ens(missing)
                else:
                    self.ens("tester", instance=height // 16)
            self.assertEqual(len(self.fh.split_calls()), n)
            self.assertEqual(self.fh.rects(self.tid())[0], before)

    def test_every_worker_at_least_16_visible_rows(self):
        for height in range(16, 121):
            self._d.cleanup()
            self._d = tempfile.TemporaryDirectory()
            self.box = self._d.name
            p = self.fill_to_capacity(height)
            hs = self.fh.heights(self.tid(), list(p.values()))
            self.assertGreaterEqual(min(hs), 16, (height, hs))

    def test_15_row_tab_refuses_without_split(self):
        self.fh = FakeHerdr(width=184, height=15)
        self.ens("lead")
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("builder")
        self.assertEqual(self.fh.split_calls(), [])

    def test_short_tab_refuses_without_split_and_records(self):
        self.fh = FakeHerdr(width=184, height=12)
        self.ens("lead")
        with self.assertRaises(tl.TeamLayoutError) as cm:
            self.ens("builder")
        self.assertIn("12", str(cm.exception))
        self.assertEqual(self.fh.split_calls(), [])
        self.assertNotIn("builder", self.table()["slots"])
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            self.assertIn("未建立", f.read())

    def test_short_tab_cli_exit_1(self):
        self.fh = FakeHerdr(width=184, height=14)
        self.ens("lead")
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tl.main(["ensure", "--tab", "i7", "--role", "builder", "--box", self.box], run=self.fh)
        self.assertEqual(rc, 1)
        self.assertIn("error", json.loads(buf.getvalue()))
        self.assertEqual(self.fh.split_calls(), [])

    def test_swaps_keep_agent_names_and_slot_table_bound_to_the_same_agent(self):
        p = self.pilot8()
        names = {k: f"i7-codex-{k.replace('#', '-')}" for k in p}
        for k, q in p.items():
            self.fh.add_agent(names[k], q)
        tl.retire_slot("i7", "tester", self.box, run=self.fh)
        p["tester"] = self.ens("tester")["pane_id"]
        self.assert_review_columns(p, ("tester#2",))
        for k in p:
            if k != "tester":
                self.assertEqual(self.table()["slots"][k], p[k])
                self.assertIn((names[k], p[k]), [(a["name"], a["pane_id"]) for a in self.fh.agents])
        self.fh.add_agent(names["tester"], p["tester"])
        tl.retire_slot("i7", "builder", self.box, run=self.fh)
        n = len(self.fh.calls)
        self.ens("builder")
        self.assertTrue([c for c in self.fh.calls[n:] if c[:2] == ["pane", "swap"]])
        agents = {a["name"]: a["pane_id"] for a in self.fh.agents}
        slots = self.table()["slots"]
        for k in p:
            if k != "builder":
                self.assertEqual(agents[names[k]], p[k], k)
                self.assertEqual(slots[k], p[k], k)
        self.assert_review_columns(slots, ("tester#2",))
        self.assertEqual(self.table()["column"], list(RIGHT) + ["tester#2"])

    def test_overflow_keeps_agents_alive(self):
        p = self.pilot8()
        self.assertEqual(sorted(self.fh._leaves(self.fh.tabs[self.tid()]["root"])), sorted(p.values()))
        self.assertEqual([c for c in self.fh.calls if c[:2] == ["pane", "close"] and c[2] in p.values()], [])


class IdempotentTest(Base):
    def assert_reused(self, role, pane):
        result = self.ens(role)
        self.assertFalse(result["created"])
        self.assertEqual(result["pane_id"], pane)
        self.assertNotIn("未建立", "".join(result["warnings"]))

    def test_narrow_tab_reuses_lead_and_builder(self):
        self.fh = FakeHerdr(width=200, height=54)
        panes = self.team(("builder",))
        self.fh.w = 120
        for role in ("lead", "builder"):
            with self.subTest(role=role):
                self.assert_reused(role, panes[role])

    def test_narrow_tab_reuses_reviewer(self):
        panes = self.team()
        self.fh.w = 120
        self.assert_reused("reviewer-spec", panes["reviewer-spec"])

    def test_narrow_tab_reuses_builder_after_table_loss(self):
        panes = self.team(("builder",))
        self.fh.add_agent("i7-codex-builder", panes["builder"])
        os.remove(tl.table_path(self.box, 7))
        self.fh.w = 120
        self.assert_reused("builder", panes["builder"])

    def test_short_tab_reuses_reviewer_over_capacity(self):
        panes = self.team()
        self.fh.h = 32
        self.assert_reused("reviewer-standards", panes["reviewer-standards"])

    def test_narrow_tab_distinguishes_unadjustable_from_not_created(self):
        self.fh = FakeHerdr(width=200, height=54)
        panes = self.team(("builder",))
        self.fh.w = 120
        with self.assertRaises(tl.TeamLayoutError) as cm:
            self.ens("tester")
        self.assertIn("未建立", str(cm.exception))
        result = self.ens("lead")
        self.assertEqual(result["pane_id"], panes["lead"])
        message = "".join(result["warnings"])
        self.assertIn("既有位置無法調整", message)
        self.assertNotIn("未建立", message)

    def test_same_role_twice_returns_same_pane_no_extra_split(self):
        self.ens("lead")
        a = self.ens("builder")
        n = len(self.fh.split_calls())
        b = self.ens("builder")
        self.assertEqual(a["pane_id"], b["pane_id"])
        self.assertFalse(b["created"])
        self.assertEqual(len(self.fh.split_calls()), n)

    def test_whole_team_twice_no_new_calls(self):
        self.team()
        n = len(self.fh.split_calls())
        self.team()
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertEqual(len([c for c in self.fh.calls if c[:2] == ["tab", "create"]]), 1)

    def test_non_lead_role_creates_tab_and_lead_first(self):
        r = self.ens("builder")
        self.assertTrue(r["created"])
        self.assertEqual(self.table()["slots"]["lead"], self.fh._leaves(self.fh.tabs[self.tid()]["root"])[0])
        self.assertEqual(len(self.fh.tabs), 1)


class RestartTest(Base):
    def test_retire_closes_old_and_new_returns_to_same_place(self):
        p = self.team()
        tid = self.tid()
        self.assertTrue(tl.retire_slot("i7", "tester", self.box, run=self.fh))
        self.assertNotIn(p["tester"], self.fh.rects(tid)[0])
        self.assertNotIn("tester", self.table()["slots"])
        new = self.ens("tester")
        self.assertTrue(new["created"])
        p["tester"] = new["pane_id"]
        self.assert_review_columns(p)
        self.assertEqual(self.table()["slots"], p)
        self.assertEqual(self.table()["column"], list(RIGHT))

    def test_vanished_pane_rebuilt_at_original_position(self):
        p = self.team()
        self.fh.kill_pane(p["reviewer-spec"])
        new = self.ens("reviewer-spec")
        self.assertTrue(new["created"])
        self.assertNotEqual(new["pane_id"], p["reviewer-spec"])
        p["reviewer-spec"] = new["pane_id"]
        self.assert_review_columns(p)
        self.assertEqual(self.table()["slots"], p)

    def test_vanished_top_pane_rebuilt_on_top(self):
        p = self.team()
        self.fh.kill_pane(p["builder"])
        new = self.ens("builder")
        self.assertEqual(self.order_by_y(self.tid())[0], new["pane_id"])
        self.assertEqual(self.table()["column"], list(RIGHT))

    def test_vanished_last_pane_rebuilt_at_bottom(self):
        p = self.team()
        self.fh.kill_pane(p["reviewer-standards"])
        new = self.ens("reviewer-standards")
        self.assertTrue(new["created"])
        self.assertNotEqual(new["pane_id"], p["reviewer-standards"])
        p["reviewer-standards"] = new["pane_id"]
        self.assert_review_columns(p)
        self.assertEqual(self.table()["slots"], p)

    def test_live_pane_reused_for_restart_in_same_pane(self):
        p = self.team()
        again = self.ens("tester")
        self.assertEqual(again["pane_id"], p["tester"])
        self.assertFalse(again["created"])

    def test_restart_keeps_equal_heights(self):
        p = self.team()
        tl.retire_slot("i7", "builder", self.box, run=self.fh)
        self.ens("builder")
        hs = self.fh.heights(self.tid(), self.order_by_y(self.tid()))
        self.assertLessEqual(max(hs) - min(hs), 2, hs)

    def test_retire_unknown_role_is_noop(self):
        self.ens("lead")
        self.assertFalse(tl.retire_slot("i7", "tester", self.box, run=self.fh))

    def test_retire_lead_refused(self):
        self.ens("lead")
        with self.assertRaises(tl.TeamLayoutError):
            tl.retire_slot("i7", "lead", self.box, run=self.fh)

    def test_restore_lead_above_reviewer_or_left_of_lone_builder(self):
        for roles in (("builder", "reviewer-spec"), ("builder",)):
            with self.subTest(roles=roles):
                tab = f"i{len(roles)}"
                slots = self.team(roles, tab=tab)
                tid = self.tid(tab)
                self.fh.kill_pane(slots.pop("lead"))
                restored = self.ens("lead", tab=tab)
                self.assertEqual(restored["tab_id"], tid)
                self.assertTrue(restored["created"])
                lead = restored["pane_id"]
                rects = self.fh.rects(tid)[0]
                self.assertCountEqual(rects, [lead, *slots.values()])
                self.assertEqual((rects[lead]["x"], rects[lead]["y"]), (0, 0))
                self.assertGreater(rects[slots["builder"]]["x"], 0)
                if "reviewer-spec" in slots:
                    reviewer = rects[slots["reviewer-spec"]]
                    self.assertEqual(reviewer["x"], 0)
                    self.assertGreater(reviewer["y"], 0)
                self.assertEqual(self.ens("lead", tab=tab)["pane_id"], lead)

    def test_reused_lead_id_never_takes_over_another_agent(self):
        slots = self.team(("builder",))
        tid = self.tid()
        occupied = slots["lead"]
        self.fh.add_agent("user-shell", occupied)
        agents = self.fh.agents.copy()
        try:
            restored = self.ens("lead")
        except tl.TeamLayoutError as exc:
            self.assertTrue(str(exc).strip())
            expected = list(slots.values())
        else:
            self.assertNotEqual(restored["pane_id"], occupied)
            self.assertEqual(restored["tab_id"], tid)
            expected = [*slots.values(), restored["pane_id"]]
        self.assertCountEqual(self.fh.rects(tid)[0], expected)
        self.assertEqual(self.fh.agents, agents)

    def test_reused_lead_id_never_takes_over_last_team_agent(self):
        slots = self.team(("builder",))
        tid = self.tid()
        occupied = slots["lead"]
        self.fh.kill_pane(slots["builder"])
        self.fh.add_agent("i7-codex-builder", occupied)
        agents = self.fh.agents.copy()
        try:
            restored = self.ens("lead")
        except tl.TeamLayoutError as exc:
            self.assertTrue(str(exc).strip())
            expected = [occupied]
        else:
            self.assertNotEqual(restored["pane_id"], occupied)
            self.assertEqual(restored["tab_id"], tid)
            expected = [occupied, restored["pane_id"]]
        self.assertCountEqual(self.fh.rects(tid)[0], expected)
        self.assertEqual(self.fh.agents, agents)

    def test_lead_vanished_is_error_not_silent_rebuild(self):
        p = self.team()
        self.fh.kill_pane(p["lead"])
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("tester", instance=2)


class CorruptTableTest(Base):
    def _corrupt(self, text):
        with open(tl.table_path(self.box, 7), "w", encoding="utf-8") as f:
            f.write(text)

    def test_garbage_table_rebuilt_from_agent_names_and_logged(self):
        p = self.team()
        for role, name in (("lead", "i7-claude-lead"), ("builder", "i7-codex-builder"), ("tester", "i7-claude-tester"),
                           ("reviewer-spec", "i7-claude-review-spec")):
            self.fh.add_agent(name, p[role])
        self._corrupt("{not json")
        n = len(self.fh.split_calls())
        r = self.ens("reviewer-spec")
        self.assertEqual(r["pane_id"], p["reviewer-spec"])
        self.assertFalse(r["created"])
        self.assertEqual(len(self.fh.split_calls()), n)
        self.assertEqual(self.table()["slots"]["builder"], p["builder"])
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("重建位置表", log)
        self.assertTrue(r["warnings"])

    def test_wrong_structure_treated_as_corrupt(self):
        self.team()
        self._corrupt(json.dumps({"version": 1, "issue": 7, "slots": {"x": 1}, "column": []}))
        t, problem = tl.load_table(self.box, 7)
        self.assertIsNone(t)
        self.assertTrue(problem)

    def test_rebuild_without_agents_falls_back_to_leftmost_lead_and_creates_missing(self):
        p = self.team(roles=())
        self._corrupt("")
        r = self.ens("builder")
        self.assertTrue(r["created"])
        self.assertEqual(self.table()["slots"]["lead"], p["lead"])
        self.assertEqual(len(self.fh.tabs), 1)

    def test_corrupt_table_and_tab_gone_recreates_tab(self):
        self.team()
        self._corrupt("[]")
        self.fh.tabs.clear()
        r = self.ens("lead")
        self.assertTrue(r["created"])
        self.assertEqual(len(self.fh.tabs), 1)
        with open(tl.log_path(self.box, 7), encoding="utf-8") as f:
            self.assertIn("損毀", f.read())

    def test_stale_table_for_closed_tab_is_discarded(self):
        self.team()
        self.fh.tabs.clear()
        r = self.ens("builder")
        self.assertTrue(r["created"])
        self.assertEqual(list(self.table()["slots"]), ["lead", "builder"])


class ResearchTest(Base):
    def test_researcher_slot_on_top_for_research_issue(self):
        p = self.team(roles=("builder", "tester"), research=True)
        r = self.ens("researcher", research=True)
        self.assertEqual(self.order_by_y(self.tid())[0], r["pane_id"])
        self.assertEqual(self.table()["column"][0], "researcher")
        self.assertTrue(self.table()["research"])
        self.assertIn("builder", p)

    def test_researcher_first_then_others_go_below(self):
        self.ens("lead", research=True)
        r = self.ens("researcher", research=True)["pane_id"]
        b = self.ens("builder", research=True)["pane_id"]
        self.assertEqual(self.order_by_y(self.tid()), [r, b])

    def test_researcher_refused_for_non_research_issue(self):
        self.ens("lead")
        with self.assertRaises(tl.TeamLayoutError):
            self.ens("researcher")
        self.assertEqual(self.fh.split_calls(), [])


class NonIssueTabTest(Base):
    def test_non_issue_tab_names_untouched(self):
        self.fh.add_tab("seggpt")
        self.fh.add_tab("worktool")
        self.fh.add_tab("i31")
        before = len(self.fh.tabs)
        for label in ("seggpt", "worktool", "demo-team", "i", "i7x"):
            with self.assertRaises(tl.TeamLayoutError):
                tl.ensure_slot(label, "builder", self.box, run=self.fh)
        self.assertEqual(len(self.fh.tabs), before)
        self.assertEqual([c for c in self.fh.calls if c[0] in ("tab", "pane") and c[1] in ("create", "split", "close")], [])

    def test_other_issue_tab_not_touched(self):
        other, root = self.fh.add_tab("i31")
        self.team()
        self.assertEqual(self.fh.tabs[other]["root"].id, root)
        self.assertEqual(len(self.fh._leaves(self.fh.tabs[other]["root"])), 1)

    def test_icon_prefixed_label_matches_existing_tab(self):
        tid, root = self.fh.add_tab("\U000f0eb5 i7")
        r = self.ens("lead")
        self.assertFalse(r["created"])
        self.assertEqual(r["tab_id"], tid)

    def test_retire_non_issue_refused(self):
        with self.assertRaises(tl.TeamLayoutError):
            tl.retire_slot("seggpt", "tester", self.box, run=self.fh)


class RemoteTest(Base):
    def test_machine_forwarded_on_every_call(self):
        self.ens("lead", machine="Win")
        self.ens("builder", machine="Win")
        self.ens("tester", machine="Win")
        self.assertTrue(self.fh.machines["Win"])
        self.assertEqual(len([c for c in self.fh.machines["Win"] if c[:2] == ["pane", "split"]]), 2)
        self.assertEqual(self.table()["machine"], "Win")

    def test_no_machine_flag_when_local(self):
        self.team()
        self.assertEqual(self.fh.machines, {})


class ForgetTest(Base):
    def test_forget_removes_table_and_log(self):
        self.team()
        tl.record(self.box, 7, "x")
        self.assertTrue(tl.forget(self.box, 7))
        self.assertFalse(os.path.exists(tl.table_path(self.box, 7)))
        self.assertFalse(os.path.exists(tl.log_path(self.box, 7)))
        self.assertFalse(tl.forget(self.box, 7))

    def test_forget_only_that_issue(self):
        self.team()
        self.ens("lead", tab="i8")
        tl.forget(self.box, 7)
        self.assertTrue(os.path.exists(tl.table_path(self.box, 8)))


class CliTest(Base):
    def run_cli(self, *a):
        import io
        from contextlib import redirect_stdout
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = tl.main(list(a), run=self.fh)
        return rc, json.loads(buf.getvalue())

    def test_ensure_cli(self):
        rc, out = self.run_cli("ensure", "--tab", "i7", "--role", "lead", "--box", self.box)
        self.assertEqual(rc, 0)
        self.assertTrue(out["created"])
        rc, out = self.run_cli("ensure", "--tab", "i7", "--role", "builder", "--box", self.box, "--ratio", "0.4")
        self.assertEqual(rc, 0)

    def test_ensure_ratio_controls_first_split_with_minimum_width(self):
        for n, ratio in enumerate(("0.3", "0.2", "0.8", "0", "1"), start=7):
            with self.subTest(ratio=ratio):
                self.fh = FakeHerdr(width=240, height=64)
                tab = f"i{n}"
                args = ("ensure", "--tab", tab, "--box", self.box, "--role")
                rc, lead = self.run_cli(*args, "lead")
                self.assertEqual(rc, 0, lead)
                rc, builder = self.run_cli(*args, "builder", "--ratio", ratio)
                if ratio in ("0", "1"):
                    self.assertEqual(rc, 1)
                    self.assertIn("ratio", builder["error"])
                    self.assertEqual(len(self.fh.rects(self.tid(tab))[0]), 1)
                    continue
                self.assertEqual(rc, 0, builder)
                rects = self.fh.rects(self.tid(tab))[0]
                widths = tuple(rects[p["pane_id"]]["width"] for p in (lead, builder))
                self.assertGreaterEqual(min(widths), 62)
                if ratio == "0.3":
                    self.assertEqual(widths, (72, 168))

    def test_ensure_ratio_survives_later_ensure_calls(self):
        for n, ratio, expected in ((7, "0.3", (72, 168)), (8, "0.7", (168, 72))):
            with self.subTest(ratio=ratio):
                self.fh = FakeHerdr(width=240, height=64)
                tab = f"i{n}"
                args = ("ensure", "--tab", tab, "--box", self.box, "--role")
                panes = {}
                for role, extra in (("lead", ()), ("builder", ("--ratio", ratio)), ("tester", ()),
                                    ("reviewer-spec", ("--ratio", "0.4"))):
                    rc, out = self.run_cli(*args, role, *extra)
                    self.assertEqual(rc, 0, out)
                    panes[role] = out["pane_id"]
                rects = self.fh.rects(self.tid(tab))[0]
                left = (rects[panes["lead"]]["width"], rects[panes["reviewer-spec"]]["width"])
                right = (rects[panes["builder"]]["width"], rects[panes["tester"]]["width"])
                self.assertEqual((left, right), ((expected[0],) * 2, (expected[1],) * 2))

    def test_ensure_ratio_allows_exactly_minimum_column_width(self):
        for n, ratio, expected in ((7, "0.25", (62, 186)), (8, "0.75", (186, 62)), (9, "0.2", (124, 124))):
            with self.subTest(ratio=ratio):
                self.fh = FakeHerdr(width=248, height=64)
                tab = f"i{n}"
                args = ("ensure", "--tab", tab, "--box", self.box, "--role")
                panes = {}
                for role, extra in (("lead", ()), ("builder", ("--ratio", ratio)), ("tester", ())):
                    rc, out = self.run_cli(*args, role, *extra)
                    self.assertEqual(rc, 0, out)
                    panes[role] = out["pane_id"]
                rects = self.fh.rects(self.tid(tab))[0]
                widths = tuple(rects[panes[role]]["width"] for role in ("lead", "builder", "tester"))
                self.assertEqual(widths, (expected[0], expected[1], expected[1]))

    def test_ensure_cli_non_issue_tab_exit_1(self):
        rc, out = self.run_cli("ensure", "--tab", "seggpt", "--role", "builder", "--box", self.box)
        self.assertEqual(rc, 1)
        self.assertIn("error", out)

    def test_forget_and_show_cli(self):
        self.team()
        rc, out = self.run_cli("show", "--tab", "i7", "--box", self.box)
        self.assertEqual(out["table"]["column"], list(RIGHT))
        rc, out = self.run_cli("forget", "--issue", "7", "--box", self.box)
        self.assertTrue(out["forgotten"])


class RoleOfAgentTest(unittest.TestCase):
    def test_names(self):
        self.assertEqual(tl.role_of_agent("i7-codex-builder"), "builder")
        self.assertEqual(tl.role_of_agent("i7-claude-review-spec"), "reviewer-spec")
        self.assertEqual(tl.role_of_agent("i7-claude-review-standards"), "reviewer-standards")
        self.assertEqual(tl.role_of_agent("i7-claude-tester"), "tester")
        self.assertEqual(tl.role_of_agent("i7-agy-researcher"), "researcher")
        self.assertIsNone(tl.role_of_agent("random"))


if __name__ == "__main__":
    unittest.main()
