import unittest

import _paths
import test_shared_review_data


FAILURES = ("FAIL: test_parse (test_parser.Parser.test_parse)\n"
            "ERROR: test_open (test_socket.Socket.test_open)\n")


class SuiteFixTaskTest(unittest.TestCase):
    def review(self):
        review = test_shared_review_data.SharedReviewTest()
        review.setUp()
        self.addCleanup(review.doCleanups)
        return review

    def fix_task(self, failures=FAILURES):
        review = self.review()
        review.status = "failure"

        def command(argv, **kw):
            result = review.command(argv, **kw)
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                return 1, failures + "log line\n" * 500 + "FAILED (failures=1, errors=1)"
            return result

        review.s.r.sh = command
        result = review.s.r.verify(7)
        self.assertEqual(result["review"], "return", result)
        review.s.r.fix(7, result["feedback"])
        task = review.s.drive.tasks["i7-codex-builder"][-1]
        self.assertIn("full-suite 失敗", task)
        return task

    def test_fix_assigns_suite_to_final_check(self):
        self.check_assignment(self.fix_task())

    def test_final_reviewer_request_to_rerun_suite_keeps_assignment(self):
        review = self.review()
        feedback = "最後把關退回：\n1. 分支落後 agent，合併並推送後再對新 head 重跑完整測試。"
        review.s.r.verify(7)
        review.s.r.fix(7, feedback)
        task = review.s.drive.tasks["i7-codex-builder"][-1]
        self.assertIn(feedback, task)
        self.check_assignment(task.replace(feedback, ""))

    def check_assignment(self, task):
        for requirement in (
            r"完整測試.{0,30}最後把關|最後把關.{0,30}完整測試",
            r"只(?:需|能)?(?:跑|執行)相關測試",
            r"(?:沒有|缺少|未取得|無).{0,12}完整測試.{0,20}(?:不算未完成|不影響完成|仍可完成|不阻擋|不得回報)",
        ):
            with self.subTest(requirement=requirement):
                self.assertRegex(task, requirement)

    def test_fix_lists_failed_and_errored_test_files(self):
        task = self.fix_task()
        for filename in ("test_parser.py", "test_socket.py"):
            with self.subTest(filename=filename):
                self.assertIn(filename, task)

    def test_fix_lists_files_failing_in_class_or_module_setup(self):
        task = self.fix_task("ERROR: setUpClass (test_database.Database)\n"
                             "ERROR: setUpModule (test_server)\n")
        for filename in ("test_database.py", "test_server.py"):
            with self.subTest(filename=filename):
                self.assertIn(filename, task)

    def test_fix_lists_timed_out_and_unimportable_test_files(self):
        task = self.fix_task(
            "TIMEOUT: herdr-tracks/tests/test_slow.py (test_slow.Slow.test_wait) (timed out after 60s)\n"
            "ERROR: test_broken (unittest.loader._FailedTest.test_broken)\n")
        for filename in ("test_slow.py", "test_broken.py"):
            with self.subTest(filename=filename):
                self.assertIn(filename, task)
