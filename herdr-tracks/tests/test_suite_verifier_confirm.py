import unittest

import test_gates as fixtures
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
