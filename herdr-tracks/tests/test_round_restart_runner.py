import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401
import lead  # noqa: E402
import lead_run  # noqa: E402
import report  # noqa: E402
import round_restart as rr  # noqa: E402
import team_layout as tl  # noqa: E402
from fake_herdr import FakeHerdr  # noqa: E402
from test_lead import FakeIO as LeadFakeIO  # noqa: E402
from test_lead_run import FakeDrive, FakeIO, RESOLVED, GOOD_BUILD, finding, make, ok  # noqa: E402

ORDER = ["builder", "tester", "reviewer-spec", "reviewer-standards"]
ROUND1 = ["i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"]


class LayoutDrive(FakeDrive):
    def __init__(self, fh, box, happy=True):
        super().__init__()
        self.fh, self.box = fh, box
        self.started, self.reused = [], []
        self.launched, self.saved = {}, set()
        self.after_start = None
        if happy:
            self.on("builder", ok(GOOD_BUILD))
            self.on("review-spec", ok(finding("spec")))
            self.on("review-standards", ok(finding("standards")))
            self.on("tester", ok(finding("tester")))

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        role = argv[argv.index("--role") + 1] if "--role" in argv else tl.role_of_agent(name)
        res = super().__call__(argv)
        if res[0] != 0:
            return res
        key = (name, self.tasks[name][-1])
        live = {a["name"] for a in self.fh.agents}
        if name in live:
            self.reused.append(name)
        elif key not in self.saved:
            pane = tl.ensure_slot("i7", role, self.box, run=self.fh)["pane_id"]
            self.fh.add_agent(name, pane)
            self.started.append(name)
            table = tl.load_table(self.box, 7)[0]
            self.launched[name] = dict(self.fh.agents[-1], before=live, slots=dict(table["slots"]), column=table["column"],
                                       rects=self.fh.rects(table["tab_id"])[0])
            if self.after_start:
                self.after_start(name)
        self.saved.add(key)
        return res


class RecIO(FakeIO):
    def __init__(self, comments=(), **kw):
        super().__init__(**kw)
        self.posted = []
        self.prior = list(comments)

    def comment(self, issue, body):
        self.posted.append(body)
        return "https://example.test/c/1"

    def issue_comments(self, issue):
        return self.prior + self.posted


class Setup:
    def __init__(self, resolved=None, comments=(), **kw):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        self.fh = FakeHerdr()
        self.fh.add_agent("i7-claude-lead", tl.ensure_slot("i7", "lead", self.box, run=self.fh)["pane_id"])
        self.drive = LayoutDrive(self.fh, self.box)
        self.io = RecIO(comments)
        extra = {"resolved": resolved} if resolved else {}
        self.r, _, self.cmds = make(self.tmp, drive=self.drive, io=self.io, herdr_run=self.fh, clock=lambda: 100.0, **extra, **kw)

    def table(self):
        return tl.load_table(self.box, 7)[0]

    def live(self):
        return sorted(a["name"] for a in self.fh.agents)

    def agent(self, name):
        return next(a for a in self.fh.agents if a["name"] == name)

    def closes(self):
        return [c for c in self.fh.calls if c[:2] == ["pane", "close"]]


class RoundRestartTest(unittest.TestCase):
    def two_rounds(self, s):
        s.r.verify(7)
        s.r.fix(7, "1. [major] x.py: 壞了 → 修")
        return s.r.verify(7)

    def test_round_two_has_new_reviewers_and_tester_but_the_same_builder(self):
        s = Setup()
        self.assertEqual(s.r.verify(7)["review"], "pass")
        builder = s.agent("i7-codex-builder")
        res = self.two_rounds_after(s)
        self.assertEqual(res["review"], "pass")
        self.assertCountEqual(s.drive.started, ["i7-codex-builder"] + ROUND1 + [name + "-r2" for name in ROUND1])
        self.assertFalse(set(ROUND1) & set(s.live()))
        self.assertIn("i7-claude-lead", s.live())
        self.assertEqual(s.agent("i7-codex-builder")["agent_session"], builder["agent_session"])
        self.assertEqual(s.agent("i7-codex-builder")["pane_id"], builder["pane_id"])
        for name in ROUND1:
            old, new = s.drive.launched[name], s.drive.launched[name + "-r2"]
            self.assertNotEqual(new["agent_session"], old["agent_session"])
            self.assertNotEqual(new["pane_id"], old["pane_id"])
        self.assertEqual(s.drive.started.count("i7-codex-builder"), 1)
        self.assertIn("i7-codex-builder", s.drive.reused)

    def two_rounds_after(self, s):
        s.r.fix(7, "1. [major] x.py: 壞了 → 修")
        return s.r.verify(7)

    def test_the_builder_pane_is_never_closed(self):
        s = Setup()
        s.r.verify(7)
        builder_pane = s.agent("i7-codex-builder")["pane_id"]
        lead_pane = s.table()["slots"]["lead"]
        self.two_rounds_after(s)
        self.assertNotIn(builder_pane, [c[2] for c in s.closes()])
        self.assertNotIn(lead_pane, [c[2] for c in s.closes()])

    def test_old_agents_are_closed_before_the_new_ones_start(self):
        s = Setup()
        s.r.verify(7)
        self.two_rounds_after(s)
        for name in ROUND1:
            self.assertFalse(set(ROUND1) & s.drive.launched[name + "-r2"]["before"])

    def test_positions_and_order_are_unchanged_after_the_restart(self):
        s = Setup()
        s.r.verify(7)
        self.two_rounds_after(s)
        for name in ROUND1:
            tab = s.drive.launched[name + "-r2"]
            self.assertEqual(tab["column"], [role for role in ORDER if role in tab["slots"]])
            self.assertEqual(tab["slots"][tl.role_of_agent(name)], tab["pane_id"])
            for x, roles in ((0, ("lead", "reviewer-spec", "reviewer-standards")),
                             (s.fh.w // 2, ("builder", "tester"))):
                panes = [tab["rects"][tab["slots"][role]] for role in roles if role in tab["slots"]]
                self.assertEqual([p["x"] for p in panes], [x] * len(panes))
                ys = [p["y"] for p in panes]
                self.assertEqual(ys, sorted(set(ys)))

    def test_every_round_up_to_five_is_fresh(self):
        s = Setup()
        s.r.verify(7)
        for _ in range(4):
            self.two_rounds_after(s)
        names = ["i7-codex-builder"] + ROUND1 + [f"{name}-r{rnd}" for rnd in range(2, 6) for name in ROUND1]
        self.assertCountEqual(s.drive.started, names)
        self.assertEqual(len({s.drive.launched[name]["agent_session"]["id"] for name in names}), 16)
        self.assertLessEqual(len(s.fh.agents), 5)

    def test_driver_gets_round_names_and_the_layout_role(self):
        s = Setup()
        s.r.verify(7)
        self.two_rounds_after(s)
        by = {c[c.index("--name") + 1]: c for c in s.drive.calls}
        self.assertEqual(by["i7-claude-review-spec-r2"][by["i7-claude-review-spec-r2"].index("--role") + 1], "reviewer-spec")
        self.assertEqual(by["i7-claude-tester-r2"][by["i7-claude-tester-r2"].index("--role") + 1], "tester")

    def test_review_task_names_the_round_and_the_fresh_context(self):
        s = Setup()
        s.r.verify(7)
        self.two_rounds_after(s)
        t = s.drive.tasks["i7-claude-review-spec-r2"][0]
        self.assertIn("第 2 輪", t)
        self.assertIn("spec-r2", t)

    def test_no_tester_account_restarts_only_the_reviewers(self):
        res_ = json.loads(json.dumps(RESOLVED))
        del res_["accounts"]["tester"]
        s = Setup(resolved=res_)
        s.r.verify(7)
        self.two_rounds_after(s)
        reviewers = ROUND1[:2]
        self.assertCountEqual(s.drive.started, ["i7-codex-builder"] + reviewers + [name + "-r2" for name in reviewers])
        self.assertFalse(set(reviewers) & set(s.live()))

    def test_plan_lists_round_one_names(self):
        s = Setup()
        self.assertEqual([x["name"] for x in lead_run.plan(s.r, "l")["steps"]],
                         ["i7-codex-builder", "i7-claude-review-spec", "i7-claude-review-standards", "i7-claude-tester"])


class StateRecordTest(unittest.TestCase):
    def test_state_file_records_each_rounds_identity_and_keeps_fix_rounds(self):
        s = Setup()
        s.r.verify(7)
        s.r.fix(7, "x")
        s.r.verify(7)
        st = rr.read_state(s.box, 7)
        self.assertEqual(st["fix_rounds"], 1)
        self.assertEqual(sorted(st["rounds"]), ["1", "2"])
        self.assertEqual(st["rounds"]["2"]["agents"]["spec"]["id"], "spec-r2")
        self.assertEqual(st["rounds"]["2"]["agents"]["spec"]["name"], "i7-claude-review-spec-r2")
        self.assertEqual(st["rounds"]["1"]["agents"]["tester"]["id"], "tester-r1")
        self.assertTrue(st["rounds"]["2"]["agents"]["spec"]["session"])
        self.assertEqual(rr.sequence_problems(st), [])

    def test_fix_does_not_erase_the_round_records(self):
        s = Setup()
        s.r.verify(7)
        s.r.fix(7, "x")
        s.r.fix(7, "y")
        st = rr.read_state(s.box, 7)
        self.assertEqual(st["fix_rounds"], 2)
        self.assertIn("1", st["rounds"])

    def test_restart_does_not_reset_the_failure_count(self):
        s = Setup()
        s.r.verify(7)
        s.r.fix(7, "x")
        s.r.verify(7)
        self.assertEqual(s.r.fix_rounds(), 1)
        res = lead.judge({"gates_ok": True, "review": "return", "feedback": "f"}, s.r.fix_rounds(), 1)
        self.assertEqual(res["action"], "escalate")


class RerunTest(unittest.TestCase):
    def test_a_rerun_in_the_same_round_does_not_restart_working_agents(self):
        s = Setup()
        s.drive.on("review-spec", (5, {"status": "running", "agent_status": "working"}))
        with self.assertRaises(lead_run.Waiting):
            s.r.verify(7)
        posted = len(s.io.posted)
        started = list(s.drive.started)
        s2, _, _ = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, clock=lambda: 999.0)
        s2.ctx.update(pr=12, built=True, round=s2.fix_rounds())
        s.drive.on("review-spec", ok(finding("spec")))
        self.assertEqual(s2.verify(7)["review"], "pass")
        self.assertEqual(len(s.io.posted), posted)
        self.assertCountEqual(started, ["i7-codex-builder"] + ROUND1[1:])
        self.assertEqual(s.drive.started, started + ROUND1[:1])


class RestartFailureTest(unittest.TestCase):
    def test_an_old_agent_that_cannot_be_closed_blocks_the_round_and_nothing_is_dispatched(self):
        s = Setup()
        s.fh.fail.add("pane close")
        s.r.verify(7)
        s.r.fix(7, "x")
        n = len(s.drive.calls)
        res = s.r.verify(7)
        self.assertIn("舊 agent 關不掉", res["blocker"])
        self.assertEqual(s.drive.calls[n:], [])
        self.assertEqual(s.drive.started.count("i7-claude-review-spec-r2"), 0)

    def test_the_failure_is_escalated_as_needs_coordinator(self):
        s = Setup()
        s.fh.fail.add("pane close")
        s.r.verify(7)
        s.r.fix(7, "x")
        res = s.r.verify(7)
        act = lead.judge(res, s.r.fix_rounds())
        self.assertEqual(act["action"], "escalate")
        self.assertEqual(report.label_for(act["escalation"]), "needs-coordinator")

    def test_a_transient_close_failure_is_retried_and_the_round_goes_on(self):
        s = Setup()
        s.r.verify(7)
        s.r.fix(7, "x")
        s.fh.flaky["pane close"] = 2
        self.assertEqual(s.r.verify(7)["review"], "pass")

    def test_a_new_agent_that_carries_over_the_old_session_is_refused(self):
        s = Setup()
        s.r.verify(7)
        old = s.drive.launched["i7-claude-review-spec"]["agent_session"]
        s.r.fix(7, "x")
        s.drive.after_start = lambda name: s.agent(name).update(agent_session=old) if name == "i7-claude-review-spec-r2" else None
        res = s.r.verify(7)
        self.assertIn("session", res["blocker"])


class EscalationTest(unittest.TestCase):
    def test_restart_failure_is_escalated_with_a_valid_block_and_the_real_reason(self):
        s = Setup()
        sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        s.io.snap = dict(s.io.snap, commits=[{"sha": sha, "subject": "docs(x): 說明（#7）", "body": "",
                                              "files": [{"path": "docs/a.md", "additions": 1, "deletions": 0}]}])
        spec_bad = {"file": "x.py", "issue": "邏輯錯", "fix": "改", "severity": "blocker",
                    "repro": {"command": "python3 -I x.py", "output": "AssertionError", "sha": sha[:7]}}
        s.drive.on("review-spec", ok(finding("spec", [spec_bad])), ok(finding("spec")))
        runner = s.r

        class IO(LeadFakeIO):
            def verify(self, issue):
                self.log.append("verify")
                return runner.verify(issue)

            def fix(self, issue, feedback):
                self.log.append(("fix", feedback))
                runner.fix(issue, feedback)

        s.fh.fail.add("pane close")
        io = IO([])
        res = lead.run_issue(7, io, max_failures=3)
        self.assertEqual(res["status"], "blocked")
        self.assertIn(("label", "needs-coordinator"), io.log)
        body = io.comments[-1]
        from handoff import check_comment, parse
        self.assertEqual(check_comment(body), [])
        self.assertIn("舊 agent 關不掉", body)
        self.assertNotIn("未通過格式或隱私檢查", body)
        self.assertNotIn("claude", body)
        self.assertNotIn("codex", body)
        self.assertEqual(s.drive.started.count("i7-claude-review-spec-r2"), 0)


class RoundCommentTest(unittest.TestCase):
    def test_each_round_leaves_a_handoff_comment_with_the_new_identities_and_the_closed_old_ones(self):
        s = Setup()
        s.drive.after_start = lambda name: name in ROUND1 and s.agent(name).update(agent_status="working")
        s.r.verify(7)
        s.r.fix(7, "x")
        s.r.verify(7)
        marks = rr.parse_markers(s.io.posted)
        self.assertEqual([m[0] for m in marks], [1, 2])
        self.assertEqual(marks[1][1], {"spec": "spec-r2", "standards": "standards-r2", "tester": "tester-r2"})
        self.assertEqual([m[2] for m in marks], [12, 12])
        self.assertIn("i7-claude-review-spec", s.io.posted[1])
        self.assertIn("closed", s.io.posted[1])
        from handoff import check_comment
        for body in s.io.posted:
            self.assertEqual(check_comment(body), [])

    def comment_of(self, rnd, pr):
        return rr.round_comment(7, rnd, {a: rr.agent_name(7, "claude", a, rnd) for a in rr.AXES}, [], pr)

    def test_markers_left_by_an_older_pr_do_not_block_the_new_pr(self):
        s = Setup(comments=[self.comment_of(k, 5) for k in (1, 2, 3)])
        self.assertEqual(s.r.verify(7)["review"], "pass")
        self.assertEqual(s.drive.started.count("i7-claude-review-spec"), 1)
        self.assertEqual([m[0] for m in rr.parse_markers(s.io.posted)], [1])

    def test_a_lost_state_file_resumes_from_the_issue_markers_and_never_goes_backwards(self):
        s = Setup(comments=[self.comment_of(2, 12)])
        res = s.r.verify(7)
        self.assertEqual(res["review"], "pass")
        self.assertEqual(s.r.ctx["round"], 2)
        self.assertEqual(s.drive.started.count("i7-claude-review-spec-r2"), 1)
        self.assertEqual(s.drive.started.count("i7-claude-review-spec"), 0)
        self.assertEqual(s.io.posted, [])
        self.assertEqual(rr.read_state(s.box, 7)["rounds"]["2"]["agents"]["spec"]["id"], "spec-r2")
        s.r.fix(7, "x")
        s.r.verify(7)
        self.assertEqual(s.r.ctx["round"], 3)

    def test_a_marker_history_that_goes_backwards_for_the_same_pr_blocks_the_round(self):
        s = Setup(comments=[self.comment_of(2, 12), self.comment_of(1, 12)])
        res = s.r.verify(7)
        self.assertIn("倒退", res["blocker"])
        self.assertEqual(s.drive.started.count("i7-claude-review-spec"), 0)

    def test_a_comment_failure_does_not_stop_the_review(self):
        s = Setup()
        def boom(issue, body):
            raise RuntimeError("gh 失敗")
        s.io.comment = boom
        self.assertEqual(s.r.verify(7)["review"], "pass")


if __name__ == "__main__":
    unittest.main()
