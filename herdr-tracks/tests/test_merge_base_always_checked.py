import json
import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, SHA, io_for, merges, view
from test_merge_conflict_queue import status, with_graphql

UNREADABLE = (1, "HTTP 503")


def stale_pr(before):
    io, run, enqueued = with_graphql(io_for([view(), view(state="MERGED")]), [before, status(state="MERGED")])
    run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}", out=json.dumps(dict(behind_by=250, ahead_by=41)))
    return io, run, enqueued


class BaseAlwaysCheckedTest(unittest.TestCase):
    def assert_sync_required(self, io, run, enqueued):
        with self.assertRaises(lead_io.StaleBaseError) as caught:
            io.merge(7, BIND)
        self.assertEqual((caught.exception.pr, caught.exception.base), (12, "agent"))
        self.assertEqual(merges(run), [])
        self.assertEqual(enqueued, [])

    def test_stale_head_must_sync_without_merge_guard(self):
        for queue in (True, False):
            with self.subTest(queue=queue):
                self.assert_sync_required(*stale_pr(status(queue=queue)))

    def test_declared_tests_do_not_skip_compare_when_queue_is_unknown(self):
        io, run, enqueued = stale_pr(UNREADABLE)
        io.queue_runs_tests = True
        self.assert_sync_required(io, run, enqueued)


if __name__ == "__main__":
    unittest.main()
