from pathlib import Path
import sys
import unittest

from test_accept_replay import red_message

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "gates"))
import commit_lint

SYSTEM = "test/bats/system/runtime_test_smoke_spec.bats"


class SystemBatsLint(unittest.TestCase):
    def test_system_command_with_separate_test_file(self):
        for command in ("just test system", f"bats {SYSTEM} --tap --print-output-on-failure"):
            with self.subTest(command=command):
                message = red_message(command, "not ok 1 opens")
                if command == "just test system":
                    message += f"\n測試檔：{SYSTEM}\n"
                self.assertEqual(commit_lint.check(message), [])

    def test_missing_file_identified(self):
        for command in ("just test system", "bats --tap --print-output-on-failure"):
            with self.subTest(command=command):
                errors = commit_lint.check(red_message(command, "not ok 1 opens"))
                self.assertRegex("\n".join(errors), r"測試檔|檔案|路徑|\.bats")

    def test_unsupported_option_identified(self):
        message = red_message(f"bats {SYSTEM} --tap --filter opens", "not ok 1 opens")
        self.assertRegex("\n".join(commit_lint.check(message)), r"filter|參數|選項")

    def test_existing_forms(self):
        for command, summary in (
            ("just test bats-path test/bats/unit/a.bats", "not ok 1 opens"),
            ("python3 -I -m unittest discover -s tests", "FAIL: test_opens"),
        ):
            with self.subTest(command=command):
                self.assertEqual(commit_lint.check(red_message(command, summary)), [])
