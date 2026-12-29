import unittest

from test_go_lint import COMMAND, lint
from test_go_replay import replay

SUMMARY = "--- FAIL: TestSum/負數_加總 (0.00s)"


def table_output(case):
    return f"--- FAIL: TestSum (0.00s)\n    --- FAIL: TestSum/{case} (0.00s)\nFAIL\nFAIL\texample/calc\t0.002s"


class TableReplay(unittest.TestCase):
    def test_subtest_only_lint(self):
        result = lint(COMMAND, SUMMARY)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_subtest_only_replay(self):
        for case, matched in (("負數_加總", True), ("正數_加總", False), ("負數_加總_溢位", False)):
            with self.subTest(case=case):
                status, output, _ = replay(self, SUMMARY, table_output(case))
                self.assertEqual(status == 0, matched, output)
