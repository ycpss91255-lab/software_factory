import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, merges
from test_merge_queue_evidence import ok, queued_pr


class QueueConfigEdgeTest(unittest.TestCase):
    def test_invalid_setting_on_stale_head_is_config_error_not_sync(self):
        for value in ("true", 1):
            for queue in (True, False):
                with self.subTest(value=value, queue=queue):
                    io, run, enqueued = queued_pr(ok(dict(behind_by=250, ahead_by=41)), queue)
                    io.queue_runs_tests = value
                    with self.assertRaises(lead_io.MergeError) as caught:
                        io.merge(7, BIND)
                    self.assertNotIsInstance(caught.exception, lead_io.MergeConflictError)
                    self.assertIn("queue_runs_tests", str(caught.exception))
                    self.assertEqual(merges(run), [])
                    self.assertEqual(enqueued, [])


if __name__ == "__main__":
    unittest.main()
