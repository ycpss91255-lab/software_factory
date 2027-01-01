import unittest

import _paths
import lead_run
import test_shared_review_data as shared


class RemoteReplayReview(unittest.TestCase):
    def setUp(self):
        self.review = shared.SharedReviewTest()
        self.review.setUp()
        self.attempts = []
        self.now = 100.0
        self.review.s.r.sh = self.command
        self.review.s.r.clock = lambda: self.now

    def command(self, argv, **kwargs):
        if "--replay" in argv:
            self.attempts.append(list(argv))
            if self.code:
                return self.code, "remote_probe_error"
        return self.review.command(argv, **kwargs)

    def restart(self):
        self.review.restart()
        self.review.s.r.clock = lambda: self.now

    def recover(self):
        self.assertEqual(self.review.tasks(), [])
        self.code = 0
        self.restart()
        result = self.review.s.r.verify(7)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.attempts, [self.attempts[0]] * 2)
        self.assertFalse(any(name.endswith("-r2") for name in self.review.events))

    def wait_for_remote(self):
        self.code = 75
        with self.assertRaises(lead_run.Waiting) as caught:
            self.review.s.r.verify(7)
        self.assertEqual(caught.exception.reason, "running")
        self.assertEqual(len(self.attempts), 1)

    def test_disconnect_retries_same_round(self):
        self.wait_for_remote()
        self.recover()

    def test_persistent_disconnect_reaches_retry_limit(self):
        self.wait_for_remote()
        self.now += lead_run.ROUND_POLL_S
        self.restart()
        result = self.review.s.r.verify(7)
        self.assertIsNone(result.get("review"), result)
        self.assertIn("逾時", result.get("blocker", ""))
        self.assertEqual(len(self.attempts), 2)
        self.assertEqual(self.review.tasks(), [])

    def test_environment_error_reports_reason_and_replays_on_resume(self):
        self.code = 78
        result = self.review.s.r.verify(7)
        self.assertIsNone(result.get("review"), result)
        self.assertIn("遠端", result.get("blocker", ""))
        self.assertIn("remote_probe_error", result["blocker"])
        self.assertEqual(len(self.attempts), 1)
        self.recover()
