import unittest

import _paths  # noqa: F401
import lead_io
from test_lead_io import FakeClock, FakeRun, REPO
from test_merge_binding import BIND, BRANCH, SHA, merges, pr_list, view
from test_merge_conflict_queue import removed, status, with_graphql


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

    def test_merge_wait_uses_configured_seconds_or_default_without_queue_evidence(self):
        for configured, expected in [(None, 900), (1200, 1200)]:
            with self.subTest(configured=configured):
                io, _, clock = merge_fixture([view()], [status(queue=False)])
                if configured is not None:
                    io.merge_timeout_s = configured
                with self.assertRaisesRegex(lead_io.MergeError, "逾時"):
                    io.merge(7, BIND)
                self.assertEqual(clock.now(), expected)

    def test_removal_after_deadline_reports_the_removal_reason(self):
        io, run, clock = merge_fixture(
            [view()],
            [status()] + [status(entry="AWAITING_CHECKS")] * 92 + [status(reason="checks_failed")],
        )
        removed(run, False)
        with self.assertRaises(lead_io.MergeError) as caught:
            io.merge(7, BIND)
        self.assertIn("移出 merge queue", str(caught.exception))
        self.assertIn("checks_failed", str(caught.exception))
        self.assertGreater(clock.now(), 900)
        self.assertEqual(len(merges(run)), 1)
