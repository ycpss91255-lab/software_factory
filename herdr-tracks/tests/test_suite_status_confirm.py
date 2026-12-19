import re
import unittest

import _paths
import test_gates as fixtures
import test_lead_run as tlr
import pr_gates
from test_suite_status import success, verdict
from test_suite_verifier import tasks
from test_suite_verifier_gate import record

SCRIPT = re.compile(r"python3\s+(?:-I\s+)?(?:\S*/)?[\w-]*suite[\w-]*\.py\s+")


def has_script(task):
    return any(SCRIPT.search(line) for line in task.splitlines())


class SuiteStatusConfirmTest(unittest.TestCase):
    def test_only_the_final_verifier_gets_the_status_script(self):
        local = tasks()
        final = local.pop("final")
        for mode, assignments in (("local", local), ("ci", tasks("full-suite"))):
            for role, task in assignments.items():
                with self.subTest(mode=mode, role=role):
                    self.assertFalse(has_script(task), "非最終驗證者拿到完整測試腳本指令")
        self.assertTrue(has_script(final), "最終驗證者缺完整測試腳本指令")

    def test_status_list_is_judged_by_the_latest_status_of_the_verifier(self):
        older, newer = "2026-01-01T00:00:00Z", "2026-01-01T01:00:00Z"
        good = dict(success("fin"), created_at=older)
        forged = dict(success("builder"), created_at=newer)
        for case, statuses in {
            "forged_success_over_failure": [forged, dict(good, state="failure")],
            "forged_success_over_pending": [forged, dict(good, state="pending")],
            "latest_failure_over_success": [dict(good, state="failure", created_at=newer), good],
            "latest_error_over_success": [dict(good, state="error", created_at=newer), good],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(statuses, comments=[record()]), 1)
        for case, statuses in {
            "forged_failure_over_success": [dict(forged, state="failure"), good],
            "forged_success_over_success": [forged, good],
            "success_over_forged_success": [dict(good, created_at=newer), dict(forged, created_at=older)],
            "rerun_success_over_failure": [dict(good, created_at=newer), dict(good, state="failure")],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(statuses), 0)

    def test_without_final_review_the_acceptance_tester_status_proves_full_suite(self):
        config = {"require_full_suite": True, "tester_account": "acc", "final_reviewer_account": None,
                  "trusted_authors": ["acc", "builder"]}

        def judge(statuses, comments):
            snapshot = fixtures.pr(comments=comments)
            snapshot.update(head_sha=fixtures.G, number=12, statuses=statuses, check_runs=[])
            return pr_gates.exit_code(pr_gates.evaluate(snapshot, config))

        claim = record(author="acc", phase="test", role="tester")
        for case, statuses in {"missing": [], "builder": [success("builder")]}.items():
            with self.subTest(case=case):
                self.assertEqual(judge(statuses, [claim]), 1)
        self.assertEqual(judge([success("acc")], []), 0)

    def test_without_final_review_the_acceptance_tester_gets_the_status_script(self):
        runner, _, _ = tlr.make(_paths.tmpdir())
        runner.ctx.update(pr=12, round=2, head="a" * 40)
        others = {
            "builder": runner.build_task(),
            "fix": runner.build_task("修正缺漏"),
            "spec": runner.review_task("spec", 12),
            "standards": runner.review_task("standards", 12),
            "final": runner.final_task(2, [], {}),
        }
        for role, task in others.items():
            with self.subTest(role=role):
                self.assertFalse(has_script(task), "非最終驗證者拿到完整測試腳本指令")
        task = runner.review_task("tester", 12)
        self.assertTrue("full-suite" in task, "缺固定 context")
        self.assertTrue("commit status" in task.lower() or "提交狀態" in task, "未交代完整測試的提交狀態")
        self.assertTrue(any(SCRIPT.search(line) and "a" * 40 in line for line in task.splitlines()),
                        "缺指定 head 的完整測試腳本指令")


if __name__ == "__main__":
    unittest.main()
