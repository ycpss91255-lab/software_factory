import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401
import lead  # noqa: E402
import round_restart  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
