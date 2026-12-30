import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
from test_lead_io import REPO, FakeRun, mk  # noqa: E402
from test_lead_resume import _block, _comment  # noqa: E402
from test_lead_run import make  # noqa: E402

ROOT = "feat/7-demo"
HEAD = ("gh", "pr", "list", "-R", REPO, "--state", "all", "--limit", "100", "--head")


def pr(number, state, branch):
    return {"number": number, "state": state, "body": "Closes #7", "headRefOid": "abc1234def5678",
            "headRefName": branch}


class IgnoredPrBranchTest(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)

    def runner(self, by_branch, comments=(), ignore=()):
        run = FakeRun()
        for branch, prs in by_branch.items():
            run.on(*HEAD, branch, out=json.dumps(prs))
        run.on(*HEAD, out="[]")
        run.on("gh", "issue", "view", "7", "-R", REPO, "--json", "comments", out=json.dumps(list(comments)))
        io, _ = mk(run)
        io.pr_snapshot = lambda *a, **k: {}
        r, _, _ = make(self.d.name, io=io, repo=REPO, ignore_prs=list(ignore))
        r.bind(io)
        return r, io

    def test_ignored_closed_pr_moves_the_new_round_to_the_next_branch(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)]}, ignore=[194])
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, ROOT + "-r2")
        self.assertEqual(io.branch, ROOT + "-r2")
        self.assertTrue(r.wt_path.endswith("/worktree/7/demo-r2"), r.wt_path)

    def test_recorded_ignore_marker_also_moves_to_the_next_branch(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)]}, comments=["<!-- herdr-tracks:ignore-pr:194 -->"])
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, ROOT + "-r2")

    def test_rerun_after_ignore_returns_to_the_new_rounds_open_pr(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)], ROOT + "-r2": [pr(210, "OPEN", ROOT + "-r2")]},
                            ignore=[194])
        r.resume_state(7)
        self.assertEqual(r.branch, ROOT + "-r2")
        self.assertEqual(io.pr_state(7)["number"], 210)

    def test_each_ignored_branch_is_skipped(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)], ROOT + "-r2": [pr(210, "CLOSED", ROOT + "-r2")]},
                            ignore=[194, 210])
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertEqual(r.branch, ROOT + "-r3")

    def test_bypass_reusing_the_same_branch_name_after_ignore_fails(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)]}, ignore=[194])
        r.resume_state(7)
        self.assertNotEqual(r.branch, ROOT)
        self.assertNotEqual(io.branch, ROOT)

    def test_without_ignore_the_same_branch_closed_pr_still_closes_the_team(self):
        r, io = self.runner({ROOT: [pr(194, "CLOSED", ROOT)]}, comments=[_comment(_block("builder", "build", pr=194))])
        st = r.resume_state(7)
        self.assertEqual((st["stage"], st["pr"]), ("closed", 194))
        self.assertEqual(r.branch, ROOT)


if __name__ == "__main__":
    unittest.main()
