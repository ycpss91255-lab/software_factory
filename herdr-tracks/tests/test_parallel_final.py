import unittest
from unittest.mock import patch

import test_shared_review_data as shared
import final_queue
from test_two_stage_review import FINAL_FIXES


class ParallelFinal(unittest.TestCase):
    def setUp(self):
        self.entries = []
        acquire = final_queue.acquire

        def enter(lock, key, box, issue, pr, head):
            self.entries.append(pr)
            return acquire(lock, key, box, issue, pr, head)

        self.enterContext(patch.object(final_queue, "acquire", enter))
        self.first = self.candidate(12)

    def candidate(self, pr):
        case = shared.SharedReviewTest()
        case.setUp()
        s = case.s
        s.r.ctx.update(pr=pr, built=True)
        s.io.require_current_base = lambda *args, **kw: None
        self.addCleanup(s.r.release_final)
        return case

    def test_reviews_overlap_before_serial_admission(self):
        second = self.candidate(13)
        events = []

        def start(name):
            if "review-final" in name:
                events.append("first started")
                if self.entries:
                    return
                self.assertEqual(second.s.r.verify(7)["review"], "pass")
                self.assertTrue(any("review-final" in e for e in second.events))
                self.assertEqual(self.entries, [13])
                second.s.r.release_final()
                events.append("second finished")

        self.first.s.drive.after_start = start
        self.assertEqual(self.first.s.r.verify(7)["review"], "pass")
        self.assertEqual(events, ["first started", "second finished"])
        self.assertEqual(self.entries, [13, 12])

    def test_rejected_review_never_enters_queue(self):
        s = self.first.s
        s.drive.on("review-final", shared.ok(FINAL_FIXES))
        result = s.r.verify(7)
        self.assertNotEqual(result["review"], "pass")
        self.assertEqual(self.entries, [])
