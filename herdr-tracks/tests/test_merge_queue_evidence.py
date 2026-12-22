import json
import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, SHA, io_for, merges, view
from test_merge_conflict_queue import status, with_graphql

FAILED = (1, "HTTP 503")


def ok(data):
    return 0, json.dumps(data)


def queued_pr(compare, queue=True):
    io, run, enqueued = with_graphql(io_for([view(), view(state="MERGED")]),
                                     [status(queue=queue), status(state="MERGED", queue=queue)])
    io.merge_guard = True
    rc, out = compare
    run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}", rc=rc, out=out)
    return io, run, enqueued


class QueueConfigTest(unittest.TestCase):
    def test_queue_with_unusable_compare_does_not_merge(self):
        for name, compare in [("lookup failed", FAILED), ("behind count missing", ok(dict(ahead_by=41)))]:
            with self.subTest(name):
                io, run, enqueued = queued_pr(compare)
                with self.assertRaises(lead_io.MergeError) as caught:
                    io.merge(7, BIND)
                self.assertNotIsInstance(caught.exception, lead_io.StaleBaseError)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])

    def test_queue_sends_stale_head_to_sync(self):
        io, run, enqueued = queued_pr(ok(dict(behind_by=250, ahead_by=41)))
        with self.assertRaises(lead_io.StaleBaseError) as caught:
            io.merge(7, BIND)
        self.assertEqual((caught.exception.pr, caught.exception.base), (12, "agent"))
        self.assertIn("同步", str(caught.exception))
        self.assertEqual(merges(run), [])
        self.assertEqual(enqueued, [])


if __name__ == "__main__":
    unittest.main()
