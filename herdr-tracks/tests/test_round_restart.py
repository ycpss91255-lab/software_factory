"""每輪 review 重啟（#247）：round_restart 的重啟檢查、識別與輪次記錄。全部以假 herdr（tests/fake_herdr.py）與臨時目錄測試。"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import comment_lint  # noqa: E402
import round_restart as rr  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402

ORDER = ["builder", "tester", "reviewer-spec", "reviewer-standards"]


def names(rnd, axes=("spec", "standards", "tester")):
    return {a: rr.agent_name(7, "claude", a, rnd) for a in axes}


class Team:
    """一個 i7 team：lead、builder 與第 1 輪的 tester／reviewer-spec／reviewer-standards，各自有 agent。"""

    def __init__(self, **kw):
        self.tmp = tempfile.mkdtemp()
        self.box = os.path.join(self.tmp, "box")
        self.fh = FakeHerdr(**kw)
        self.panes = {}
        for role, nm in (("lead", "i7-claude-lead"), ("builder", "i7-codex-builder"), ("tester", "i7-claude-tester"),
                         ("reviewer-spec", "i7-claude-review-spec"), ("reviewer-standards", "i7-claude-review-standards")):
            self.panes[role] = tl.ensure_slot("i7", role, self.box, run=self.fh)["pane_id"]
            self.fh.add_agent(nm, self.panes[role])

    def start(self, rnd, nm=None, **kw):
        return rr.start_round(7, "i7", self.box, rnd, nm or names(rnd), self.fh, kw.pop("clock", lambda: 100.0), **kw)

    def table(self):
        return tl.load_table(self.box, 7)[0]

    def launch(self, role, name):
        """模擬 herdr_drive：ensure_slot 補回原位再 agent start。"""
        pane = tl.ensure_slot("i7", role, self.box, run=self.fh)["pane_id"]
        self.fh.add_agent(name, pane)
        return pane

    def live(self):
        return sorted(a["name"] for a in self.fh.agents)

    def closes(self):
        return [c for c in self.fh.calls if c[:2] == ["pane", "close"]]


class NamingTest(unittest.TestCase):
    def test_layout_roles(self):
        self.assertEqual([rr.layout_role(a) for a in rr.AXES], ["reviewer-spec", "reviewer-standards", "tester"])

    def test_unknown_axis_is_an_error(self):
        with self.assertRaises(ValueError):
            rr.layout_role("builder")

    def test_identity_has_no_cli_name_and_carries_the_round(self):
        self.assertEqual(rr.identity("spec", 2), "spec-r2")
        self.assertEqual(rr.identity("tester", 1), "tester-r1")

    def test_round_one_keeps_the_plain_name_and_later_rounds_add_the_round(self):
        self.assertEqual(rr.agent_name(7, "claude", "spec", 1), "i7-claude-review-spec")
        self.assertEqual(rr.agent_name(7, "claude", "standards", 2), "i7-claude-review-standards-r2")
        self.assertEqual(rr.agent_name(7, "claude", "tester", 3), "i7-claude-tester-r3")

    def test_every_round_name_maps_back_to_its_layout_role(self):
        for rnd in (1, 2, 5):
            for axis in rr.AXES:
                self.assertEqual(tl.role_of_agent(rr.agent_name(7, "claude", axis, rnd)), rr.layout_role(axis))


class StateTest(unittest.TestCase):
    def test_update_keeps_other_keys(self):
        box = os.path.join(tempfile.mkdtemp(), "box")
        rr.update_state(box, 7, fix_rounds=2)
        rr.update_state(box, 7, rounds={"1": {"started": 1}})
        st = rr.read_state(box, 7)
        self.assertEqual(st["fix_rounds"], 2)
        self.assertEqual(st["rounds"], {"1": {"started": 1}})

    def test_missing_or_broken_state_reads_as_empty(self):
        box = os.path.join(tempfile.mkdtemp(), "box")
        self.assertEqual(rr.read_state(box, 7), {})
        os.makedirs(box)
        with open(rr.state_path(box, 7), "w") as f:
            f.write("{broken")
        self.assertEqual(rr.read_state(box, 7), {})

    def test_state_file_is_the_lead_state_file(self):
        self.assertTrue(rr.state_path("/b", 7).endswith("/b/lead-7.state.json"))


class StartRoundTest(unittest.TestCase):
    def test_old_reviewers_and_tester_are_closed_and_builder_is_untouched(self):
        t = Team()
        builder_pane, lead_pane = t.panes["builder"], t.panes["lead"]
        res = t.start(2)
        self.assertEqual(t.live(), ["i7-claude-lead", "i7-codex-builder"])
        self.assertNotIn(builder_pane, [c[2] for c in t.closes()])
        self.assertNotIn(lead_pane, [c[2] for c in t.closes()])
        self.assertEqual(sorted(r["name"] for r in res["retired"]),
                         ["i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"])
        self.assertTrue(all(r["result"] == "closed" for r in res["retired"]))
        self.assertEqual(t.table()["slots"]["builder"], builder_pane)

    def test_new_agents_come_back_in_the_original_positions(self):
        t = Team()
        tid = t.table()["tab_id"]
        t.start(2)
        for role, nm in (("tester", "i7-claude-tester-r2"), ("reviewer-spec", "i7-claude-review-spec-r2"),
                         ("reviewer-standards", "i7-claude-review-standards-r2")):
            t.launch(role, nm)
        tab = t.table()
        self.assertEqual(tab["column"], ORDER)
        ys = [t.fh.rects(tid)[0][tab["slots"][k]]["y"] for k in ORDER]
        self.assertEqual(ys, sorted(ys))
        self.assertEqual(len(set(ys)), 4)
        self.assertEqual(t.live(), sorted(["i7-claude-lead", "i7-codex-builder", "i7-claude-tester-r2",
                                           "i7-claude-review-spec-r2", "i7-claude-review-standards-r2"]))

    def test_positions_hold_over_many_rounds(self):
        t = Team()
        for rnd in (2, 3, 4):
            t.start(rnd)
            for role, axis in (("tester", "tester"), ("reviewer-spec", "spec"), ("reviewer-standards", "standards")):
                t.launch(role, rr.agent_name(7, "claude", axis, rnd))
            self.assertEqual(t.table()["column"], ORDER)
        self.assertEqual(len(t.fh.agents), 5)

    def test_state_records_the_round_identity_and_what_was_retired(self):
        t = Team()
        t.start(2, clock=lambda: 123.0)
        r = rr.read_state(t.box, 7)["rounds"]["2"]
        self.assertEqual(r["started"], 123.0)
        self.assertTrue(r["restarted"])
        self.assertEqual({a: v["id"] for a, v in r["agents"].items()},
                         {"spec": "spec-r2", "standards": "standards-r2", "tester": "tester-r2"})
        self.assertEqual({a: v["name"] for a, v in r["agents"].items()}, names(2))
        self.assertEqual(sorted(x["name"] for x in r["retired"]),
                         ["i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"])

    def test_fix_rounds_survive_the_restart_record(self):
        t = Team()
        rr.update_state(t.box, 7, fix_rounds=2)
        t.start(3)
        self.assertEqual(rr.read_state(t.box, 7)["fix_rounds"], 2)

    def test_rerun_of_the_same_round_does_not_restart_again(self):
        t = Team()
        t.start(2)
        for role, axis in (("tester", "tester"), ("reviewer-spec", "spec"), ("reviewer-standards", "standards")):
            t.launch(role, rr.agent_name(7, "claude", axis, 2))
        before = list(t.fh.calls)
        res = t.start(2)
        self.assertTrue(res["resumed"])
        self.assertEqual(res["retired"], [])
        self.assertEqual(t.fh.calls[len(before):], [])
        self.assertEqual(len(t.fh.agents), 5)

    def test_a_leftover_agent_with_the_expected_name_is_not_reused(self):
        t = Team()
        old_pane = t.panes["reviewer-spec"]
        res = t.start(1, nm=names(1))   # 第 1 輪的名字就是舊名；狀態裡沒有本輪記錄，所以那個 agent 不是本輪啟動的
        self.assertIn(old_pane, [c[2] for c in t.closes()])
        self.assertIn("i7-claude-review-spec", [r["name"] for r in res["retired"]])
        self.assertNotIn("i7-claude-review-spec", t.live())

    def test_name_reused_from_the_previous_round_is_refused_before_anything_is_dispatched(self):
        t = Team()
        t.start(2)
        calls = len(t.fh.calls)
        with self.assertRaises(rr.RestartFailed) as cm:
            t.start(3, nm={**names(3), "spec": names(2)["spec"]})
        self.assertIn("spec", str(cm.exception))
        self.assertIn("第 2 輪", str(cm.exception))
        self.assertNotIn("claude", str(cm.exception))
        self.assertEqual(t.fh.calls[calls:], [])

    def test_other_issues_and_tabs_are_not_touched(self):
        t = Team()
        _, p8 = t.fh.add_tab("i8")
        t.fh.add_agent("i8-claude-tester", p8)
        _, pw = t.fh.add_tab("worktool")
        t.fh.add_agent("i7-claude-tester-elsewhere", pw)
        t.start(2)
        self.assertIn("i8-claude-tester", t.live())
        self.assertIn("i7-claude-tester-elsewhere", t.live())

    def test_without_a_tester_account_only_the_reviewers_are_restarted(self):
        t = Team()
        res = t.start(2, nm=names(2, ("spec", "standards")))
        self.assertIn("i7-claude-tester", t.live())
        self.assertEqual(sorted(r["name"] for r in res["retired"]), ["i7-claude-review-spec", "i7-claude-review-standards"])

    def test_no_tab_yet_means_nothing_to_retire(self):
        tmp = tempfile.mkdtemp()
        fh = FakeHerdr()
        res = rr.start_round(7, "i7", os.path.join(tmp, "box"), 1, names(1), fh, lambda: 1.0)
        self.assertEqual(res["retired"], [])
        self.assertEqual([c for c in fh.calls if c[:2] == ["pane", "close"]], [])


class RebuildTest(unittest.TestCase):
    def test_a_lost_position_table_is_rebuilt_from_round_suffixed_agent_names(self):
        t = Team()
        t.start(2)
        panes = {}
        for role, axis in (("tester", "tester"), ("reviewer-spec", "spec"), ("reviewer-standards", "standards")):
            panes[role] = t.launch(role, rr.agent_name(7, "claude", axis, 2))
        os.remove(tl.table_path(t.box, 7))
        tl.ensure_slot("i7", "builder", t.box, run=t.fh)
        tab = t.table()
        for role, pane in panes.items():
            self.assertEqual(tab["slots"][role], pane)
        self.assertEqual(tab["column"], ORDER)


class RestartFailureTest(unittest.TestCase):
    def test_an_agent_that_cannot_be_closed_is_retried_once_then_reported(self):
        t = Team()
        t.fh.fail.add("pane close")
        with self.assertRaises(rr.RestartFailed) as cm:
            t.start(2)
        self.assertIn("reviewer-spec", str(cm.exception))   # 訊息會進上報的交接區塊：只寫角色與 pane，不寫含 CLI 名稱的 agent 名稱（#24）
        self.assertNotIn("claude", str(cm.exception))
        self.assertNotIn("codex", str(cm.exception))
        # 位置表的 retire 試一次、之後依 pane id 直接關並重試一次：同一個 pane 至少被嘗試 3 次
        spec_pane = t.panes["reviewer-spec"]
        self.assertGreaterEqual([c[2] for c in t.closes()].count(spec_pane), 3)
        self.assertIn("i7-claude-review-spec", t.live())

    def test_failure_does_not_mark_the_round_as_restarted_and_ensure_is_not_called(self):
        t = Team()
        splits = len(t.fh.split_calls())
        t.fh.fail.add("pane close")
        with self.assertRaises(rr.RestartFailed):
            t.start(2)
        self.assertFalse(rr.read_state(t.box, 7).get("rounds", {}).get("2", {}).get("restarted"))
        self.assertEqual(len(t.fh.split_calls()), splits)

    def test_a_transient_close_failure_succeeds_on_the_retry(self):
        t = Team(flaky={"pane close": 2})
        res = t.start(2)
        self.assertEqual(sorted(r["name"] for r in res["retired"]),
                         ["i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"])
        self.assertEqual(t.live(), ["i7-claude-lead", "i7-codex-builder"])

    def test_rerun_after_a_failed_restart_tries_again_from_the_pane_ids(self):
        t = Team()
        t.fh.fail.add("pane close")
        with self.assertRaises(rr.RestartFailed):
            t.start(2)
        t.fh.fail.clear()
        res = t.start(2)
        self.assertEqual(t.live(), ["i7-claude-lead", "i7-codex-builder"])
        self.assertTrue(rr.read_state(t.box, 7)["rounds"]["2"]["restarted"])
        self.assertEqual(len(res["retired"]), 3)


class HerdrErrorTest(unittest.TestCase):
    def test_a_herdr_failure_while_checking_is_a_restart_failure_not_a_crash(self):
        t = Team()
        t.fh.fail.add("agent list")
        with self.assertRaises(rr.RestartFailed) as cm:
            t.start(2)
        self.assertIn("herdr", str(cm.exception))
        self.assertFalse(rr.read_state(t.box, 7).get("rounds", {}).get("2", {}).get("restarted"))

    def test_a_herdr_failure_while_confirming_is_a_restart_failure(self):
        t = Team()
        t.start(2)
        t.launch("reviewer-spec", "i7-claude-review-spec-r2")
        t.fh.fail.add("agent list")
        with self.assertRaises(rr.RestartFailed):
            rr.confirm_fresh(7, "i7", t.box, 2, "spec", "i7-claude-review-spec-r2", t.fh)


class ConfirmFreshTest(unittest.TestCase):
    def setUp(self):
        self.t = Team()
        rr.update_state(self.t.box, 7, rounds={"1": {"started": 1.0, "restarted": True, "agents": {
            "spec": {"id": "spec-r1", "name": "i7-claude-review-spec", "session": json.dumps({"id": "sess-4"}, sort_keys=True)}}}})

    def test_new_agent_is_recorded_with_pane_and_session(self):
        self.t.start(2)
        pane = self.t.launch("reviewer-spec", "i7-claude-review-spec-r2")
        rr.confirm_fresh(7, "i7", self.t.box, 2, "spec", "i7-claude-review-spec-r2", self.t.fh)
        a = rr.read_state(self.t.box, 7)["rounds"]["2"]["agents"]["spec"]
        self.assertEqual(a["pane"], pane)
        self.assertEqual(json.loads(a["session"]), self.t.fh.agents[-1]["agent_session"])

    def test_session_from_the_previous_round_is_refused(self):
        self.t.start(2)
        pane = self.t.launch("reviewer-spec", "i7-claude-review-spec-r2")
        self.t.fh.agents[-1]["agent_session"] = {"id": "sess-4"}   # 新名字、同一個 session：其實是舊 agent
        with self.assertRaises(rr.RestartFailed) as cm:
            rr.confirm_fresh(7, "i7", self.t.box, 2, "spec", "i7-claude-review-spec-r2", self.t.fh)
        self.assertIn("session", str(cm.exception))
        self.assertIn("spec-r2", str(cm.exception))
        self.assertNotIn("claude", str(cm.exception))

    def test_agent_started_before_the_round_began_is_refused(self):
        self.t.start(2, clock=lambda: 500.0)
        pane = tl.ensure_slot("i7", "reviewer-spec", self.t.box, run=self.t.fh)["pane_id"]
        self.t.fh.add_agent("i7-claude-review-spec-r2", pane, started_at=400.0)
        with self.assertRaises(rr.RestartFailed) as cm:
            rr.confirm_fresh(7, "i7", self.t.box, 2, "spec", "i7-claude-review-spec-r2", self.t.fh)
        self.assertIn("早於本輪", str(cm.exception))
        self.assertNotIn("claude", str(cm.exception))

    def test_agent_started_after_the_round_began_is_fine(self):
        self.t.start(2, clock=lambda: 500.0)
        pane = tl.ensure_slot("i7", "reviewer-spec", self.t.box, run=self.t.fh)["pane_id"]
        self.t.fh.add_agent("i7-claude-review-spec-r2", pane, started_at=501.0)
        rr.confirm_fresh(7, "i7", self.t.box, 2, "spec", "i7-claude-review-spec-r2", self.t.fh)

    def test_an_agent_that_is_no_longer_listed_is_not_an_error(self):
        self.t.start(2)
        self.assertEqual(rr.confirm_fresh(7, "i7", self.t.box, 2, "spec", "i7-claude-review-spec-r2", self.t.fh), {})


def rounds(**per):
    return {"rounds": {str(r): {"agents": {a: {"id": rr.identity(a, r), "name": n} for a, n in ag.items()}}
                       for r, ag in per.items()}}


class SequenceTest(unittest.TestCase):
    def test_fresh_rounds_have_no_problem(self):
        st = {"rounds": {"1": {"agents": {"spec": {"id": "spec-r1", "name": "a", "session": "s1"}}},
                         "2": {"agents": {"spec": {"id": "spec-r2", "name": "b", "session": "s2"}}}}}
        self.assertEqual(rr.sequence_problems(st), [])

    def test_same_name_in_consecutive_rounds_is_a_problem_and_the_name_is_not_echoed(self):
        st = {"rounds": {"1": {"agents": {"spec": {"id": "spec-r1", "name": "i7-claude-review-spec"}}},
                         "2": {"agents": {"spec": {"id": "spec-r2", "name": "i7-claude-review-spec"}}}}}
        probs = rr.sequence_problems(st)
        self.assertTrue(any("名稱" in p and "spec" in p for p in probs))
        self.assertFalse(any("claude" in p for p in probs))

    def test_same_session_in_consecutive_rounds_is_a_problem(self):
        st = {"rounds": {"1": {"agents": {"tester": {"id": "tester-r1", "name": "a", "session": "s"}}},
                         "2": {"agents": {"tester": {"id": "tester-r2", "name": "b", "session": "s"}}}}}
        self.assertTrue(any("session" in p for p in rr.sequence_problems(st)))

    def test_same_identity_in_consecutive_rounds_is_a_problem(self):
        st = {"rounds": {"1": {"agents": {"spec": {"id": "spec-r1", "name": "a"}}},
                         "2": {"agents": {"spec": {"id": "spec-r1", "name": "b"}}}}}
        self.assertTrue(any("識別" in p for p in rr.sequence_problems(st)))

    def test_empty_state_is_fine(self):
        self.assertEqual(rr.sequence_problems({}), [])


class MarkerTest(unittest.TestCase):
    def comment(self, rnd, axes=rr.AXES, pr=12):
        return rr.round_comment(7, rnd, {a: rr.agent_name(7, "claude", a, rnd) for a in axes}, [], pr)

    def ids(self, rnd):
        return {"spec": f"spec-r{rnd}", "standards": f"standards-r{rnd}", "tester": f"tester-r{rnd}"}

    def test_marker_lists_each_identity_and_the_pr(self):
        self.assertEqual(rr.round_marker(2, ("spec", "standards", "tester"), 12),
                         "<!-- herdr-tracks:review-round:2 pr=12 spec=spec-r2 standards=standards-r2 tester=tester-r2 -->")

    def test_markers_are_read_back_from_comments_in_order_with_their_pr(self):
        got = rr.parse_markers([self.comment(1), "別的留言", self.comment(2, pr=13)])
        self.assertEqual(got, [(1, self.ids(1), 12), (2, self.ids(2), 13)])

    def test_comment_has_prose_names_and_a_valid_handoff_block_that_passes_the_comment_lint(self):
        from handoff import check_comment, parse
        retired = [{"round": 1, "axis": "spec", "name": "i7-claude-review-spec", "result": "closed"}]
        body = rr.round_comment(7, 2, names(2), retired, 12)
        self.assertEqual(check_comment(body), [])
        self.assertEqual(parse(body)["pr"], 12)
        self.assertIn("第 2 輪", body)
        self.assertIn("i7-claude-review-spec-r2", body)
        self.assertIn("i7-claude-review-spec", body)
        self.assertIn("closed", body)
        bad = [r for r in comment_lint.lint(body) if r["level"] == "gate" and r["status"] == "fail"]
        self.assertEqual(bad, [])

    def test_increasing_rounds_are_fine(self):
        self.assertEqual(rr.marker_problems(rr.parse_markers([self.comment(1), self.comment(2), self.comment(3)]), 12), [])

    def test_the_same_marker_posted_twice_is_not_a_problem(self):
        self.assertEqual(rr.marker_problems(rr.parse_markers([self.comment(1), self.comment(1)]), 12), [])

    def test_same_round_with_a_different_identity_is_a_problem(self):
        bad = self.comment(2).replace("spec=spec-r2", "spec=spec-r1")
        self.assertTrue(rr.marker_problems(rr.parse_markers([self.comment(2), bad]), 12))

    def test_round_going_backwards_is_a_problem(self):
        probs = rr.marker_problems(rr.parse_markers([self.comment(2), self.comment(1)]), 12)
        self.assertTrue(any("倒退" in p for p in probs))

    def test_identity_not_matching_its_round_is_a_problem(self):
        bad = self.comment(3).replace("tester=tester-r3", "tester=tester-r2")
        self.assertTrue(rr.marker_problems(rr.parse_markers([self.comment(2), bad]), 12))

    def test_markers_of_another_pr_are_ignored(self):
        old = [self.comment(k, pr=5) for k in (1, 2, 3)]
        self.assertEqual(rr.marker_problems(rr.parse_markers(old + [self.comment(1, pr=12)]), 12), [])

    def test_the_latest_round_of_a_pr(self):
        ms = rr.parse_markers([self.comment(1, pr=5), self.comment(3, pr=5), self.comment(2, pr=12)])
        self.assertEqual(rr.latest_round(ms, 12), 2)
        self.assertEqual(rr.latest_round(ms, 5), 3)
        self.assertEqual(rr.latest_round(ms, 99), 0)


if __name__ == "__main__":
    unittest.main()
