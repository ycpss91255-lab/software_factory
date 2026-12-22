import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, merges
from test_merge_queue_evidence import FAILED, ok, queued_pr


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

    def test_unusable_compare_names_undeclared_queue_as_reason(self):
        for name, compare in [("lookup failed", FAILED), ("behind count missing", ok(dict(ahead_by=41)))]:
            with self.subTest(name):
                io, run, enqueued = queued_pr(compare)
                with self.assertRaises(lead_io.MergeError) as caught:
                    io.merge(7, BIND)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])
                self.assertRegex(str(caught.exception), r"(?i)queue|佇列")
                self.assertRegex(str(caught.exception), r"未宣告|未設定|沒有宣告|未明確")
                self.assertIn("測試", str(caught.exception))
                self.assertIn("同步", str(caught.exception))


if __name__ == "__main__":
    unittest.main()
