import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402
sys.path.insert(0, HERE)
import handoff  # noqa: E402
import round_restart  # noqa: E402
import test_gate_fail_count as g  # noqa: E402
import test_handoff_skeleton as sk  # noqa: E402
import test_lead_run as tlr  # noqa: E402


def names(drive):
    return [c[c.index("--name") + 1] for c in drive.calls]


def gh_user(drive, name):
    c = [c for c in drive.calls if c[c.index("--name") + 1] == name][-1]
    return c[c.index("--gh-user") + 1]


class RedoTest(unittest.TestCase):
    def run_once(self, s, state=None):
        runs = g.Runs()
        if state:
            round_restart.update_state(runs.box, 7, **state)
        r = runs.runner(s)
        res = r.verify(7)
        if res.get("gates_ok") is False:
            r.fix(7, res["feedback"])
        return r, res

    def test_tester_comment_goes_back_to_that_rounds_tester(self):
        r, res = self.run_once(g.snap(g.cmt(g.TESTER)))
        d = r.drive
        self.assertEqual(names(d), ["i7-claude-tester-r3"])
        self.assertEqual(gh_user(d, "i7-claude-tester-r3"), "tst")
        t = d.tasks["i7-claude-tester-r3"][-1]
        self.assertIn("缺少欄位 task_hash", t)
        self.assertIn("未知欄位 id", t)
        self.assertIn("tester-r3", t)
        b = sk.skeleton_block(t)
        self.assertEqual(handoff.validate(b), [])
        self.assertEqual((b["phase"], b["role"], b["head_sha"]), ("test", "tester", g.HEAD))

    def test_reviewer_comment_goes_back_by_identity_in_the_prose(self):
        bad = dict(g.TESTER, phase="review", role="reviewer")
        r, _ = self.run_once(g.snap(g.cmt(bad, author="rev", prose="## spec-r2 審查")))
        self.assertEqual(names(r.drive), ["i7-claude-review-spec-r2"])
        self.assertEqual(gh_user(r.drive, "i7-claude-review-spec-r2"), "rev")
        self.assertEqual(sk.skeleton_block(r.drive.tasks["i7-claude-review-spec-r2"][-1])["role"], "reviewer")

    def test_reviewer_comment_without_identity_is_a_blocker_not_the_builder(self):
        bad = dict(g.TESTER, phase="review", role="reviewer")
        r, res = self.run_once(g.snap(g.cmt(bad, author="rev", prose="審查結論")))
        self.assertIn("blocker", res)
        self.assertNotIn("i7-codex-builder", names(r.drive))

    def test_builder_comment_still_goes_to_the_builder(self):
        bad = dict(g.TESTER, phase="build", role="builder")
        r, _ = self.run_once(g.snap(g.cmt(bad, author="bld", prose="完成實作")))
        self.assertEqual(names(r.drive), ["i7-codex-builder"])

    def test_other_gate_failures_still_go_to_the_builder(self):
        s = g.snap(g.cmt(g.TESTER))
        s["body"] = "沒有 Closes"
        r, _ = self.run_once(s)
        self.assertEqual(names(r.drive), ["i7-codex-builder"])

    def test_recorded_agent_name_is_used(self):
        state = {"rounds": {"3": {"agents": {"tester": {"id": "tester-r3", "name": "i7-claude-tester-r3x"}}}}}
        r, _ = self.run_once(g.snap(g.cmt(g.TESTER)), state=state)
        self.assertEqual(names(r.drive), ["i7-claude-tester-r3x"])

    def test_redo_task_is_stable_so_a_rerun_resumes_the_same_task(self):
        runs, tasks = g.Runs(), []
        for _ in range(2):
            r = runs.runner(g.snap(g.cmt(g.TESTER)))
            r.fix(7, r.verify(7)["feedback"])
            tasks.append(r.drive.tasks["i7-claude-tester-r3"][-1])
        self.assertEqual(tasks[0], tasks[1])
        self.assertEqual(r.fix_rounds(), 1)


if __name__ == "__main__":
    unittest.main()
