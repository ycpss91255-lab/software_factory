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
