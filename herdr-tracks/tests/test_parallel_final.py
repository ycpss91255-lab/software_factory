import unittest
from unittest.mock import patch

import test_shared_review_data as shared
import final_queue
from test_two_stage_review import FINAL_FIXES


class ParallelFinal(unittest.TestCase):
    def setUp(self):
        self.entries = []
        acquire = final_queue.acquire

        def enter(lock, key, box, issue, pr, head, while_waiting=None):
            self.entries.append(pr)
            return acquire(lock, key, box, issue, pr, head, while_waiting)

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

    def sync(self, patch_id):
        import lead_io
        from test_two_stage_review import FINAL_PASS

        case = self.first
        s = case.s
        old = case.head
        new = "d" * 40
        reviewed = []
        suites = []

        def require(pr, base, head, **kw):
            if head == old:
                raise lead_io.StaleBaseError(pr, base, "behind")

        def update(pr, head):
            case.head = new
            s.io.snap["body"] = s.io.snap["body"].replace(old, new)
            s.io.snap.update(head_sha=new, commits=[shared.red(), shared.green("bld", sha=new)])
            return new

        def command(argv, **kw):
            if any(str(a).endswith("full_suite.py") for a in argv):
                suites.append(argv[argv.index("--head") + 1])
            code, out = case.command(argv, **kw)
            if "diff" in argv and "--name-only" not in argv and case.head == new:
                if patch_id and patch_id != "a" * 40:
                    out = out.replace("+new_value", "+resolved")
            return code, out

        def start(name):
            if "review-final" in name:
                reviewed.append(case.head)

        s.drive.after_start = start
        s.drive.on("review-final", shared.ok(FINAL_PASS), shared.ok(FINAL_PASS))
        s.r.sh = command
        s.r.patch_id_fn = lambda: "a" * 40 if case.head == old else patch_id
        s.io.require_current_base = require
        s.io.update_branch = lambda *args: None
        s.io.wait_for_updated_head = update
        result = s.r.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(result["binding"]["head_sha"], new)
        self.assertIn(new, suites)
        self.assertEqual(reviewed, [old] if patch_id == "a" * 40 else [old, new])

    def test_sync_same_diff_reuses_review_and_tests_new_head(self):
        self.sync("a" * 40)

    def test_sync_changed_resolution_requires_new_review(self):
        self.sync("b" * 40)

    def test_sync_unknown_diff_requires_new_review(self):
        self.sync(None)

    def test_restart_after_queue_interruption_reviews_unrelated_head(self):
        from test_two_stage_review import FINAL_PASS, TWO

        case = self.first
        s = case.s
        old, new = case.head, "c" * 40
        reviewed = []

        def interrupt(*args, **kw):
            raise InterruptedError("queue")

        def start(name):
            if "review-final" in name:
                reviewed.append(case.head)

        s.drive.after_start = start
        s.drive.on("review-final", shared.ok(FINAL_PASS), shared.ok(FINAL_PASS))
        s.io.require_current_base = interrupt
        s.r.patch_id_fn = lambda: "a" * 40
        with self.assertRaisesRegex(InterruptedError, "queue"):
            s.r.verify(7)
        s.r.release_final()
        case.head = new
        s.io.snap["body"] = s.io.snap["body"].replace(old, new)
        s.io.snap.update(head_sha=new, commits=[shared.red(), shared.green("bld", sha=new)])
        s.io.require_current_base = lambda *args, **kw: None
        runner, _, _ = shared.make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh,
                                   resolved=TWO, clock=lambda: 999.0)
        self.addCleanup(runner.release_final)
        runner.ctx.update(pr=12, built=True, round=runner.fix_rounds())
        runner.sh = case.command
        runner.patch_id_fn = lambda: "a" * 40
        result = runner.verify(7)
        self.assertEqual(result["review"], "pass", result)
        self.assertEqual(result["binding"]["head_sha"], new)
        self.assertEqual(reviewed, [old, new])
