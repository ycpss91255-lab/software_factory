import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


class TestAll(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.suites = [self.root / name / "tests" for name in ("herdr-tracks", "worktree-tools")]
        for suite in self.suites:
            suite.mkdir(parents=True)

    def fixture(self, suite, *outcomes):
        source = "import unittest\n\nclass Sample(unittest.TestCase):\n"
        if not outcomes:
            source += "    pass\n"
        for index, passed in enumerate(outcomes):
            source += f"    def test_{index}(self):\n        self.assertTrue({passed})\n"
        (suite / "test_sample.py").write_text(source, encoding="utf-8")

    def run_script(self):
        script = Path(__file__).resolve().parents[2] / "test-all"
        self.assertTrue(script.is_file(), "缺少 test-all 入口，無法取得結束碼與輸出")
        shutil.copy2(script, self.root)
        return subprocess.run(
            ["./test-all"], cwd=self.root, capture_output=True, text=True, timeout=30
        )

    def test_total_includes_both_suites(self):
        self.fixture(self.suites[0], True)
        self.fixture(self.suites[1], True, True)
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        totals = re.findall(r"^tests=(\d+)$", result.stdout, re.M)
        self.assertEqual(totals[-1:], ["3"], result.stdout)
        summaries = re.findall(r"^Ran (\d+) tests? in ", result.stderr, re.M)
        if summaries:
            self.assertEqual(summaries[-1], "3", result.stderr)

    def test_failure_in_either_suite(self):
        for failing in self.suites:
            with self.subTest(failing=failing.parent.name):
                for suite in self.suites:
                    self.fixture(suite, suite != failing)
                result = self.run_script()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("tests=2", result.stdout.splitlines())

    def test_empty_suite_is_failure(self):
        for empty, populated in (self.suites, self.suites[::-1]):
            with self.subTest(empty=empty.parent.name):
                self.fixture(empty)
                self.fixture(populated, True, True)
                result = self.run_script()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn("tests=2", result.stdout.splitlines())

    def test_missing_suite_is_failure(self):
        for missing, present in (self.suites, self.suites[::-1]):
            with self.subTest(missing=missing.parent.name):
                shutil.rmtree(missing, ignore_errors=False)
                present.mkdir(exist_ok=True)
                self.fixture(present, True)
                result = self.run_script()
                self.assertNotEqual(result.returncode, 0, result.stdout)

    def test_zero_tests_in_one_suite_is_failure(self):
        source = "import unittest\n\nclass Sample(unittest.TestCase):\n    pass\n"
        for empty, populated in (self.suites, self.suites[::-1]):
            with self.subTest(empty=empty.parent.name):
                (empty / "test_sample.py").write_text(source, encoding="utf-8")
                self.fixture(populated, True, True)
                result = self.run_script()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                totals = re.findall(r"^tests=(\d+)$", result.stdout, re.M)
                self.assertEqual(totals[-1:], ["2"], result.stdout)

    def test_missing_suite_still_reports_total(self):
        for missing, present in (self.suites, self.suites[::-1]):
            with self.subTest(missing=missing.parent.name):
                shutil.rmtree(missing)
                present.mkdir(exist_ok=True)
                self.fixture(present, True, True)
                result = self.run_script()
                self.assertNotEqual(result.returncode, 0, result.stdout)
                totals = re.findall(r"^tests=(\d+)$", result.stdout, re.M)
                self.assertEqual(totals[-1:], ["2"], result.stdout)
