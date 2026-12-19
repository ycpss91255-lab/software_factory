import re
import unittest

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


if __name__ == "__main__":
    unittest.main()
