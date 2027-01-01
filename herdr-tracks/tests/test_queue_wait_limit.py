import unittest

import _paths  # noqa: F401
import lead_io
from test_lead_io import FakeClock, FakeRun, REPO
from test_merge_binding import BIND, BRANCH, SHA, merges, pr_list, view
from test_merge_conflict_queue import status, with_graphql


def merge_fixture(views, statuses):
    run = FakeRun()
    run.on("gh", "pr", "list", out=pr_list((12, SHA)))
    run.on("gh", "pr", "view", seq=views)
    clock = FakeClock()
    io = lead_io.LeadIO(REPO, "lead-acct", run=run, clock=clock.now, sleep=clock.sleep, poll_s=10)
    io.branch = BRANCH
    with_graphql((io, run), statuses)
    return io, run, clock


class QueueWaitLimitTest(unittest.TestCase):
    def test_awaiting_checks_at_deadline_can_still_merge(self):
        io, run, clock = merge_fixture(
            [view()] * 92 + [view(state="MERGED")],
            [status(), status(entry="QUEUED"), status(entry="AWAITING_CHECKS")],
        )
        result = io.merge(7, BIND)
        self.assertEqual(result["pr"], 12)
        self.assertGreater(clock.now(), 900)
        self.assertEqual(len(merges(run)), 1)
