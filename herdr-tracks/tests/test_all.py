import os
import re
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch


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

    def run_script(self, *args):
        script = Path(__file__).resolve().parents[2] / "test-all"
        self.assertTrue(script.is_file(), "缺少 test-all 入口，無法取得結束碼與輸出")
        shutil.copy2(script, self.root)
        return subprocess.run(
            ["./test-all", *args], cwd=self.root, capture_output=True, text=True, timeout=30
        )

    def test_isolated_worker_reports_all_tests(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_isolated.py").write_text(f"""
import sys
import unittest

sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
import isolation
isolation.install()

class Probe(unittest.TestCase):
    def test_guard(self):
        self.assertTrue(isolation.installed())
""", encoding="utf-8")
        with patch.dict(os.environ, TMPDIR="/tmp"):
            result = self.run_script("-j", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=2", result.stdout.splitlines())

    def test_isolated_worker_abnormal_end_names_test(self):
        self.fixture(self.suites[1], True)
        for ending in ("os._exit(17)", "time.sleep(10)"):
            with self.subTest(ending=ending):
                (self.suites[0] / "test_isolated.py").write_text(f"""
import os
import sys
import time
import unittest

sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
import isolation
isolation.install()

class Probe(unittest.TestCase):
    def test_first(self):
        self.assertTrue(isolation.installed())

    def test_interrupted(self):
        {ending}
""", encoding="utf-8")
                with patch.dict(os.environ, TMPDIR="/tmp"):
                    result = self.run_script("-j", "2", "--timeout", "3")
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("test_isolated.py", output)
                self.assertIn("Probe.test_interrupted", output)

    def test_parallel_final_gates(self):
        self.fixture(self.suites[1], True)
        for module, case in (("test_lead_grace", "GraceTest"),
                             ("test_lead_reviewer_grace", "ReviewerGraceTest")):
            (self.suites[0] / f"test_parallel_{module}.py").write_text(f"""
import os, socket, sys, threading, time, unittest
from pathlib import Path

class Parallel(unittest.TestCase):
    def test_grace(self):
        os.environ.pop("HERDR_TRACKS_TEST_LANG_CONFIG", None)
        sys.path.insert(0, {str(Path(__file__).resolve().parent)!r})
        import {module}

        class Grace({module}.{case}):
            def completed(self, tmp):
                drive = self.screen.drive

                def observe(argv):
                    if argv[argv.index("--name") + 1].endswith("-review-final"):
                        root = Path(__file__).parent
                        with socket.socket(socket.AF_UNIX) as marker:
                            marker.bind(os.path.relpath(root / "{module}.final"))
                        deadline = time.monotonic() + 5
                        while len(list(root.glob("*.final"))) < 2:
                            self.assertLess(time.monotonic(), deadline, "兩個最後把關未同時進入")
                            threading.Event().wait(0.02)
                    return drive(argv)

                self.screen.drive = observe
                super().completed(tmp)

        result = unittest.TestResult()
        unittest.defaultTestLoader.loadTestsFromTestCase(Grace).run(result)
        self.assertEqual(result.testsRun, 1)
        self.assertTrue(result.wasSuccessful(), result.errors + result.failures)
""")
        result = self.run_script("-j", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=3", result.stdout.splitlines())
        self.assertEqual(len(list(self.suites[0].glob("*.final"))), 2)

    def test_parallel_files(self):
        self.fixture(self.suites[1], True)
        for name in ("left", "right"):
            (self.suites[0] / f"test_{name}.py").write_text(f"""
import os, tempfile, time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_overlap(self):
        root = Path(__file__).parent
        (root / '{name}.pid').write_text(str(os.getpid()))
        (root / '{name}.tmp').write_text(tempfile.gettempdir())
        deadline = time.monotonic() + 3
        while len(list(root.glob('*.pid'))) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        self.assertEqual(len(list(root.glob('*.pid'))), 2)
""")
        result = self.run_script("--jobs", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=3", result.stdout.splitlines())
        for suffix in ("pid", "tmp"):
            values = {p.read_text() for p in self.suites[0].glob(f"*.{suffix}")}
            self.assertEqual(len(values), 2)
        for directory in values:
            self.assertFalse(Path(directory).exists())

    def peak_overlap(self, count, *args):
        self.fixture(self.suites[1], True)
        for index in range(count):
            (self.suites[0] / f"test_slot{index}.py").write_text(f"""
import time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_slot(self):
        root = Path(__file__).parent
        begin = time.monotonic()
        (root / '{index}.begin').touch()
        deadline = begin + 3
        while len(list(root.glob('*.begin'))) < 2 and time.monotonic() < deadline:
            time.sleep(0.02)
        time.sleep(0.3)
        (root / '{index}.span').write_text(f'{{begin}} {{time.monotonic()}}')
""")
        result = self.run_script(*args)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn(f"tests={count + 1}", result.stdout.splitlines())
        spans = [tuple(map(float, p.read_text().split())) for p in self.suites[0].glob("*.span")]
        self.assertEqual(len(spans), count)
        return max(sum(begin <= moment < end for begin, end in spans) for moment, _ in spans)

    def test_jobs_limit(self):
        self.assertEqual(self.peak_overlap(4, "--jobs", "2"), 2)

    def test_remote_parallel_and_jobs_precedence(self):
        for limit, args, expected in (("1", ("--jobs", "2"), 2), ("2", (), 2), ("1", (), 1)):
            for marker in self.suites[0].iterdir():
                if marker.suffix in {".begin", ".span"}:
                    marker.unlink()
            with patch.dict(os.environ, HERDR_REMOTE_PARALLEL=limit):
                self.assertEqual(self.peak_overlap(2, *args), expected, (limit, args))

    def test_default_jobs_parallel(self):
        self.enterContext(patch.dict(os.environ))
        os.environ.pop("HERDR_REMOTE_PARALLEL", None)
        meminfo = Path("/proc/meminfo")
        memory = re.search(r"^MemAvailable:\s+(\d+) kB", meminfo.read_text(), re.M) if meminfo.exists() else None
        if (os.cpu_count() or 1) < 2 or not memory or int(memory[1]) < 4 * 1024 ** 2:
            self.skipTest("需要 2 核與 4 GiB 可用記憶體，才能確認預設值會同時執行")
        self.assertEqual(self.peak_overlap(2), 2)

    def test_split_long_file(self):
        self.fixture(self.suites[1], True)
        source = "import os, unittest\nfrom pathlib import Path\n"
        for index in range(100):
            source += f"""
class Case{index}(unittest.TestCase):
    def test_probe(self):
        Path(__file__).with_suffix('.' + str(os.getpid())).touch()
"""
        (self.suites[0] / "test_preflight.py").write_text(source)
        result = self.run_script("--jobs", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=101", result.stdout.splitlines())
        markers = [p for p in self.suites[0].glob("test_preflight.*") if p.suffix[1:].isdigit()]
        self.assertGreaterEqual(len(markers), 2)

    def test_split_single_class(self):
        self.fixture(self.suites[1], True)
        source = """
import os, unittest
from pathlib import Path

class Case(unittest.TestCase):
"""
        for index in range(100):
            source += f"""
    def test_{index}(self):
        Path(__file__).with_suffix('.' + str(os.getpid())).touch()
"""
        (self.suites[0] / "test_preflight.py").write_text(source)
        result = self.run_script("--jobs", "2")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("tests=101", result.stdout.splitlines())
        markers = [p for p in self.suites[0].glob("test_preflight.*") if p.suffix[1:].isdigit()]
        self.assertGreaterEqual(len(markers), 2)

    def test_count_mismatch(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import os, sys, time, unittest

class Probe(unittest.TestCase):
    def test_present(self):
        pass

    def test_missing(self):
        pass

    def run(self, result=None):
        if self._testMethodName == 'test_missing':
            return result
        return super().run(result)
""")
        result = self.run_script()
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("test_probe.py", output)

    def test_count_exceeds_collected(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import unittest

class Probe(unittest.TestCase):
    def test_repeated(self):
        pass

    def run(self, result=None):
        super().run(result)
        return super().run(result)
""")
        result = self.run_script()
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("test_probe.py", output)

    def test_failure_details(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import os, sys, time, unittest

class Probe(unittest.TestCase):
    @unittest.expectedFailure
    def test_unexpected_success(self):
        print('probe-diagnostic', file=sys.stderr)
""")
        result = self.run_script()
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("test_probe.py", output)
        self.assertIn("test_unexpected_success", output)
        self.assertIn("probe-diagnostic", output)

    def test_worker_exit(self):
        for code in (0, 17):
            with self.subTest(code=code):
                self.fixture(self.suites[1], True)
                (self.suites[0] / "test_probe.py").write_text("""
import os, sys, time, unittest

class Probe(unittest.TestCase):
    def test_exit(self):
        print('early-exit', file=sys.stderr, flush=True)
        os._exit(CODE)
""".replace("CODE", str(code)))
                result = self.run_script()
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("test_probe.py", output)
                self.assertIn("early-exit", output)
                self.assertIn("Probe.test_exit", output)

    def test_empty_file(self):
        for suite in self.suites:
            self.fixture(suite, True)
        (self.suites[0] / "test_empty.py").touch()
        result = self.run_script()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tests=2", result.stdout.splitlines())
        self.assertIn("test_empty.py", result.stdout + result.stderr)

    def test_worker_timeout(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import os, sys, time, unittest

class Probe(unittest.TestCase):
    def test_slow(self):
        time.sleep(3)
""")
        result = self.run_script("--timeout", "1")
        output = result.stdout + result.stderr
        self.assertNotEqual(result.returncode, 0, output)
        self.assertIn("test_probe.py", output)
        self.assertRegex(output.lower(), "timeout|timed out|逾時")
        self.assertIn("Probe.test_slow", output)

    def test_import_stage_failure_names_file(self):
        for statement in ("time.sleep(10)", "os._exit(17)"):
            with self.subTest(statement=statement):
                self.fixture(self.suites[0], True)
                self.fixture(self.suites[1], True)
                (self.suites[0] / "test_probe.py").write_text(f"import os, time\n{statement}\n")
                result = self.run_script("--timeout", "3")
                output = result.stdout + result.stderr
                self.assertNotEqual(result.returncode, 0, output)
                self.assertIn("test_probe.py", output)

    def test_timeout_stops_worker(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_slow(self):
        root = Path(__file__).parent
        (root / 'begin').write_text(str(time.monotonic()))
        time.sleep(5)
        (root / 'finished').touch()
""")
        result = self.run_script("--timeout", "3")
        begin = float((self.suites[0] / "begin").read_text())
        time.sleep(max(0, begin + 5.5 - time.monotonic()))
        self.assertFalse((self.suites[0] / "finished").exists(), result.stdout + result.stderr)

    def test_sigterm_stops_worker_and_cleans_temp(self):
        self.fixture(self.suites[1], True)
        (self.suites[0] / "test_probe.py").write_text("""
import os, tempfile, time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_wait(self):
        marker = Path(__file__).with_name('worker')
        marker.write_text(f'{os.getpid()} {tempfile.gettempdir()}')
        marker.rename(marker.with_name('ready'))
        time.sleep(15)
""")
        shutil.copy2(Path(__file__).resolve().parents[2] / "test-all", self.root)
        ready = self.suites[0] / "ready"
        with subprocess.Popen(
            ["./test-all", "--jobs", "1"], cwd=self.root,
            env=dict(os.environ, TMPDIR=str(self.root)),
        ) as runner:
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and runner.poll() is None and time.monotonic() < deadline:
                    time.sleep(0.02)
                self.assertTrue(ready.exists())
                pid, directory = ready.read_text().split(" ", 1)
                self.assertTrue(Path(directory).is_dir())
                runner.terminate()
                self.assertNotEqual(runner.wait(timeout=5), 0)
                with self.assertRaises(ProcessLookupError):
                    os.kill(int(pid), 0)
                self.assertFalse(Path(directory).exists())
            finally:
                if runner.poll() is None:
                    runner.kill()

    def test_abnormal_end_cleans_temp(self):
        for ending in ("os._exit(17)", "time.sleep(5)"):
            with self.subTest(ending=ending):
                self.fixture(self.suites[1], True)
                (self.suites[0] / "test_probe.py").write_text(f"""
import os, tempfile, time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_leftover(self):
        leftover = tempfile.mkdtemp(prefix='i936-leftover-')
        Path(__file__).with_name('leftover').write_text(leftover)
        {ending}
""")
                result = self.run_script("--timeout", "3")
                leftover = Path((self.suites[0] / "leftover").read_text())
                self.addCleanup(shutil.rmtree, leftover, ignore_errors=True)
                self.assertFalse(leftover.exists(), result.stdout + result.stderr)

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
