import unittest

import test_gates as fixtures
import test_suite_verifier as tasks
import test_suite_verifier_gate as gate


class SuiteVerifierConfirmTest(unittest.TestCase):
    def test_ci_check_completed_without_success_blocks_merge(self):
        passed = {"name": "full-suite", "head_sha": fixtures.G, "status": "completed", "conclusion": "success"}
        config = {"full_suite_ci_check": "full-suite"}
        self.assertEqual(gate.verdict([], [passed], **config), 0)
        for conclusion in ("skipped", "cancelled", "neutral", "timed_out"):
            with self.subTest(conclusion=conclusion):
                self.assertEqual(gate.verdict([], [dict(passed, conclusion=conclusion)], **config), 1)

    def test_mentioning_the_record_line_is_not_a_record(self):
        self.assertEqual(gate.verdict([gate.record()]), 0)
        mention = gate.record()
        mention["body"] = mention["body"].replace(
            "完整測試通過：test --all (exit 0)", "尚未執行，所以不能寫「完整測試通過：test --all (exit 0)」。")
        self.assertEqual(gate.verdict([mention]), 1)

    def test_final_reviewer_task_names_the_configured_ci_check(self):
        final = tasks.tasks("matrix-suite-q7")["final"]
        self.assertIn("a" * 40, final)
        self.assertTrue("matrix-suite-q7" in final, "最後把關任務沒有指出要查的 CI 檢查名稱")

    def test_fenced_example_does_not_prove_full_suite_success(self):
        partial = gate.record(command="test --changed")
        partial["body"] = (
            "只跑部分測試：test --changed (exit 0)\n"
            "紀錄範例：\n```text\n完整測試通過：test --all (exit 0)\n```\n"
            + partial["body"].split("\n", 1)[1]
        )
        self.assertEqual(gate.verdict([partial]), 1)

    def test_pass_line_after_handoff_json_does_not_prove_full_suite_success(self):
        partial = gate.record(command="test --changed")
        partial["body"] = (
            "只跑部分測試：test --changed (exit 0)\n"
            + partial["body"].split("\n", 1)[1]
            + "\n完整測試通過：test --all (exit 0)"
        )
        self.assertEqual(gate.verdict([partial]), 1)
