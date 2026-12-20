import json
import subprocess
import unittest

import test_suite_integration as fixtures


class SuiteSkippedRunTest(unittest.TestCase):
    setUp = fixtures.SuiteIntegrationTest.setUp
    guard = fixtures.SuiteIntegrationTest.guard

    def test_zero_exit_without_running_tests_is_not_success(self):
        (self.repo / "checks/test_required.py").write_text("import os\nos._exit(0)\n")
        result = subprocess.run(self.command, env=self.env, capture_output=True, text=True)
        rows = json.loads(self.log.read_text())
        with self.subTest("status"):
            self.assertNotIn("success", [row["state"] for row in rows])
        with self.subTest("exit"):
            self.assertNotEqual(result.returncode, 0, result.stdout)
        with self.subTest("merge"):
            self.assertIn("full-suite", self.guard() or "")
