import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import lead  # noqa: E402
import round_restart  # noqa: E402
from test_lead_io import FakeRun, mk  # noqa: E402
from test_lead_resume import _block, _comment  # noqa: E402
from test_lead_run import FakeIO, make  # noqa: E402

ROOT = "feat/7-demo"


def closed(n, branch):
    return {"number": n, "state": "CLOSED", "headRefOid": "abc1234def5678", "headRefName": branch}


def final(pr):
    return _comment(_block(lead.ROLE, "report", pr=pr))


class BranchIO(FakeIO):
    def __init__(self, prs=None, comments=()):
        super().__init__()
        self.prs, self.comment_bodies, self.branch = dict(prs or {}), list(comments), None
        self.lookups = []

    def pr_state(self, issue):
        self.lookups.append(self.branch)
        return self.prs.get(self.branch)

    def issue_comments(self, issue):
        return self.comment_bodies


class ReportedTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self, prs=None, comments=()):
        io = BranchIO(prs, comments)
        r, drive, cmds = make(self.d.name, io=io)
        r.bind(io)
        return r, io

    def test_report_for_another_pr_does_not_count_as_reported(self):
        merged = {"number": 12, "state": "MERGED", "headRefOid": "f" * 14, "headRefName": ROOT}
        r, io = self.mk({ROOT: merged}, [final(300)])
        self.assertFalse(r.resume_state(7)["reported"])



class NewAttemptTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self, prs=None, comments=()):
        io = BranchIO(prs, comments)
        r, drive, cmds = make(self.d.name, io=io)
        r.bind(io)
        return r, io

    def test_finished_closed_pr_starts_a_new_round_on_the_next_branch(self):
        r, io = self.mk({ROOT: closed(409, ROOT)}, [final(409)])
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, ROOT + "-r2")
        self.assertEqual(io.branch, ROOT + "-r2")
        self.assertTrue(r.wt_path.endswith("/worktree/7/demo-r2"), r.wt_path)
        self.assertFalse(r.closed_unmerged)
        self.assertIsNone(r.ctx["pr"])

    def test_closed_pr_without_its_own_final_report_still_closes_the_team(self):
        r, io = self.mk({ROOT: closed(409, ROOT)}, [final(300)])
        st = r.resume_state(7)
        self.assertEqual(st["stage"], "closed")
        self.assertEqual(st["pr"], 409)
        self.assertEqual(r.branch, ROOT)

    def test_each_finished_attempt_moves_one_branch_further(self):
        r, io = self.mk({ROOT: closed(409, ROOT), ROOT + "-r2": closed(420, ROOT + "-r2")}, [final(409), final(420)])
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, ROOT + "-r3")

    def test_rerun_of_the_new_round_picks_the_same_branch(self):
        prs = {ROOT: closed(409, ROOT), ROOT + "-r2": {"number": 430, "state": "OPEN", "headRefOid": "f" * 14,
                                                        "headRefName": ROOT + "-r2"}}
        r, io = self.mk(prs, [final(409)])
        r.resume_state(7)
        self.assertEqual(r.branch, ROOT + "-r2")

    def test_closed_new_round_without_report_closes_that_round(self):
        r, io = self.mk({ROOT: closed(409, ROOT), ROOT + "-r2": closed(430, ROOT + "-r2")}, [final(409)])
        st = r.resume_state(7)
        self.assertEqual((st["stage"], st["pr"]), ("closed", 430))
        self.assertEqual(r.branch, ROOT + "-r2")

    def test_old_report_does_not_mark_the_new_rounds_merge_as_reported(self):
        merged = {"number": 430, "state": "MERGED", "headRefOid": "f" * 14, "headRefName": ROOT + "-r2"}
        r, io = self.mk({ROOT: closed(409, ROOT), ROOT + "-r2": merged}, [final(409)])
        st = r.resume_state(7)
        self.assertEqual((st["stage"], st["pr"], st["reported"]), ("wrapup", 430, False))

    def test_abandon_targets_the_current_round_not_the_finished_one(self):
        r, io = self.mk({ROOT: closed(409, ROOT)}, [final(409)])
        self.assertEqual(r.abandon_state(7), (None, ""))
        self.assertEqual(r.branch, ROOT + "-r2")
        self.assertFalse(r.already_reported(7, None))
        self.assertTrue(r.already_reported(7, 409))


class StaleStateTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def mk(self):
        io = BranchIO({ROOT: closed(409, ROOT)}, [final(409)])
        r, drive, cmds = make(self.d.name, io=io)
        r.bind(io)
        return r

    def seed(self, r, **extra):
        round_restart.update_state(r.box, 7, fix_rounds=2, rounds={"1": {"restarted": True, "pr": 409, "agents": {}}},
                                   **extra)

    def test_old_attempt_state_is_kept_aside_and_the_new_round_starts_from_zero(self):
        r = self.mk()
        self.seed(r)
        r.resume_state(7)
        self.assertEqual(r.fix_rounds(7), 0)
        self.assertNotIn("1", round_restart.read_state(r.box, 7).get("rounds") or {})
        kept = [f for f in os.listdir(r.box) if f.startswith("lead-7.") and f != "lead-7.state.json"]
        self.assertEqual(len(kept), 1, kept)
        with open(os.path.join(r.box, kept[0]), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["fix_rounds"], 2)

    def test_rerun_of_the_new_round_keeps_its_own_state(self):
        r = self.mk()
        self.seed(r)
        r.resume_state(7)
        round_restart.update_state(r.box, 7, fix_rounds=1)
        r2 = self.mk()
        r2.resume_state(7)
        self.assertEqual(r2.fix_rounds(7), 1)
        self.assertEqual(len([f for f in os.listdir(r.box) if f.startswith("lead-7.")]), 2)

    def test_first_attempt_state_is_left_alone(self):
        io = BranchIO({}, [])
        r, drive, cmds = make(self.d.name, io=io)
        r.bind(io)
        self.seed(r)
        r.resume_state(7)
        self.assertEqual(r.fix_rounds(7), 2)
        self.assertEqual(r.branch, ROOT)


class HeadLookupRun(FakeRun):
    def __init__(self, by_head):
        super().__init__()
        self.by_head = by_head

    def __call__(self, cmd, env=None, stdin=None):
        if cmd[:3] == ["gh", "pr", "list"]:
            self.calls.append((list(cmd), (env or {}).get("GH_TOKEN")))
            if "--head" in cmd:
                return 0, json.dumps(self.by_head.get(cmd[cmd.index("--head") + 1], []))
            recent = [dict(closed(1000 + i, f"feat/{1000 + i}-x"), body=f"Closes #{1000 + i}") for i in range(100)]
            return 0, json.dumps(recent)
        return super().__call__(cmd, env, stdin)


class HeadLookupTest(unittest.TestCase):
    def test_old_pr_outside_the_recent_window_is_still_found_by_branch(self):
        run = HeadLookupRun({ROOT: [dict(closed(409, ROOT), body="Closes #7")]})
        io, _ = mk(run)
        io.branch = ROOT
        self.assertEqual(io.pr_state(7)["number"], 409)

    def test_lookup_asks_github_for_the_branch(self):
        run = HeadLookupRun({})
        io, _ = mk(run)
        io.branch = ROOT + "-r2"
        io.pr_state(7)
        cmd = [c for c in run.cmds() if c[:3] == ["gh", "pr", "list"]][0]
        self.assertEqual(cmd[cmd.index("--head") + 1], ROOT + "-r2")
        self.assertIn("all", cmd)

    def test_pr_on_the_branch_for_another_issue_does_not_count(self):
        run = HeadLookupRun({ROOT: [dict(closed(409, ROOT), body="Closes #8")]})
        io, _ = mk(run)
        io.branch = ROOT
        self.assertIsNone(io.pr_state(7))


if __name__ == "__main__":
    unittest.main()
