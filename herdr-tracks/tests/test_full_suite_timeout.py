import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2]
HEAD = "a" * 40
PROBE = """
import os, signal, time, unittest
from pathlib import Path

class Probe(unittest.TestCase):
    def test_stuck(self):
        signal.signal(signal.SIGTERM, signal.SIG_IGN)
        Path('worker').write_text(str(os.getpid()))
        time.sleep(7)
"""


def running(pid):
    try:
        return Path(f"/proc/{pid}/stat").read_text().split(") ")[1][0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


class FullSuiteTimeout(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.output = self.root / "output"
        self.log = self.root / "suite.log"
        for name, source in {
            "git": f'if sys.argv[1:] == ["rev-parse", "HEAD"]: print("{HEAD}")',
            "gh": f"""
if sys.argv[1] == "pr":
    print('{{"url":"https://example.org/a/b/pull/1","state":"OPEN","headRefOid":"{HEAD}"}}')
elif sys.argv[2] == "user":
    print("tester")
elif "--paginate" in sys.argv:
    print("[[]]")
""",
        }.items():
            tool = self.root / name
            tool.write_text(f"#!{sys.executable}\nimport sys\n{source}\n")
            tool.chmod(0o755)

    def start(self, command, total=10, single=120, launcher=()):
        config = self.root / "config.toml"
        config.write_text(
            f'[forge]\nfull_suite_command = "{command}"\n'
            f'full_suite_timeout = {total}\nfull_suite_test_timeout = {single}\n'
            f'full_suite_log = {json.dumps(str(self.log))}\n'
        )
        env = dict(os.environ, GH_TOKEN="fixture", PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        with self.output.open("w") as stream:
            self.proc = subprocess.Popen(
                [*launcher, sys.executable, "-I", ROOT / "herdr-tracks/use/full_suite.py",
                 "--pr", "1", "--head", HEAD, "--worktree", self.root, "--config", config],
                stdout=stream, stderr=subprocess.STDOUT, env=env, start_new_session=True,
            )
        self.addCleanup(self.stop)

    def stop(self):
        if self.proc.poll() is None:
            self.proc.terminate()
        for pid in getattr(self, "pids", []):
            if running(pid):
                os.kill(pid, signal.SIGKILL)
        self.proc.wait(timeout=5)

    def wait_for(self, condition, seconds):
        end = time.monotonic() + seconds
        while not condition():
            if time.monotonic() >= end:
                self.fail(self.output.read_text())
            time.sleep(0.02)

    def test_named_unittest_respects_worktree_import_and_isolation(self):
        (self.root / "helper931.py").write_text("VALUE = 931\n")
        (self.root / "test_named931.py").write_text("""
import unittest
from helper931 import VALUE

class Named(unittest.TestCase):
    def test_value(self):
        self.assertEqual(VALUE, 931)
""")
        target = "test_named931.Named.test_value"
        for flags in ("-I ", ""):
            with self.subTest(flags=flags):
                self.start(f"python3 {flags}-m unittest {target}")
                code = self.proc.wait(timeout=6)
                output = self.output.read_text()
                if flags:
                    self.assertNotEqual(code, 0, output)
                    self.assertIn("No module named 'test_named931'", output)
                else:
                    self.assertEqual(code, 0, output)
                    self.assertIn("Ran 1 test", output)
                    self.assertIn("full-suite success", output)

    def test_worker_output_streams_and_survives_suite_timeout(self):
        shutil.copy2(ROOT / "test-all", self.root)
        for suite in ("herdr-tracks", "worktree-tools"):
            folder = self.root / suite / "tests"
            folder.mkdir(parents=True)
            (folder / "test_stream.py").write_text("""
import sys, time, unittest

class Stream(unittest.TestCase):
    def test_stream(self):
        print("MARK931-out", flush=True)
        print("MARK931-err", file=sys.stderr, flush=True)
        time.sleep(10)
""")
        self.start("python3 -I test-all --jobs 1", total=3)
        markers = ("MARK931-out", "MARK931-err")
        deadline = time.monotonic() + 2.5
        streamed = False
        while time.monotonic() < deadline and self.proc.poll() is None:
            if self.log.exists() and all(m in self.log.read_text() for m in markers):
                streamed = True
                break
            time.sleep(0.02)
        self.assertNotEqual(self.proc.wait(timeout=6), 0)
        self.assertIn("test_stream", self.output.read_text())
        for marker in markers:
            self.assertIn(marker, self.log.read_text())
        self.assertTrue(streamed)

    def test_passing_suite_finishes_and_stops_leftover_process(self):
        shutil.copy2(ROOT / "test-all", self.root)
        quick = "import unittest\nclass Quick(unittest.TestCase):\n    def test_ok(self): pass\n"
        leftover = """
import subprocess, sys, unittest
from pathlib import Path

class Leftover(unittest.TestCase):
    def test_ok(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(14)"])
        Path("worker").write_text(str(child.pid))
"""
        for suite, source in [("herdr-tracks", leftover), ("worktree-tools", quick)]:
            folder = self.root / suite / "tests"
            folder.mkdir(parents=True)
            (folder / "test_probe.py").write_text(source)
        self.start("python3 -I test-all --jobs 1", total=6)
        self.wait_for(lambda: self.proc.poll() is not None, 10)
        self.pids = [int((self.root / "worker").read_text())]
        output = self.output.read_text()
        self.assertEqual(self.proc.returncode, 0, output)
        self.assertIn("full-suite success", output)
        self.assertFalse(running(self.pids[0]), output)

    def test_suite_timeout_stops_uncooperative_worker(self):
        shutil.copy2(ROOT / "test-all", self.root)
        quick = "import unittest\nclass Quick(unittest.TestCase):\n    def test_ok(self): pass\n"
        for suite, source in [("herdr-tracks", PROBE), ("worktree-tools", quick)]:
            folder = self.root / suite / "tests"
            folder.mkdir(parents=True)
            (folder / "test_probe.py").write_text(source)
        self.start("python3 -I test-all --jobs 1", total=2)
        worker = self.root / "worker"
        self.wait_for(lambda: worker.exists() and worker.read_text(), 4)
        self.pids = [int(worker.read_text())]
        self.wait_for(lambda: self.proc.poll() is not None, 4)
        output = self.output.read_text()
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertFalse(running(self.pids[0]), output)
        self.assertIn("test_stuck", output)
        self.assertIn("full-suite failure", output)

    def test_interrupt_and_shutdown_stop_nested_command(self):
        (self.root / "outer.py").write_text("""
import subprocess, sys
subprocess.run([sys.executable, "inner.py"])
""")
        (self.root / "inner.py").write_text("""
import os, signal, time
from pathlib import Path
signal.signal(signal.SIGTERM, signal.SIG_IGN)
Path("ready").write_text(f"{os.getppid()} {os.getpid()} {os.getpgrp()}")
time.sleep(7)
""")
        ready = self.root / "ready"
        for sig in (signal.SIGINT, signal.SIGTERM):
            with self.subTest(sig=sig):
                ready.unlink(missing_ok=True)
                self.start("python3 -I outer.py")
                try:
                    self.wait_for(lambda: ready.exists() and ready.read_text(), 4)
                    outer, inner, group = map(int, ready.read_text().split())
                    self.pids = [outer, inner]
                    self.proc.send_signal(sig)
                    self.wait_for(lambda: self.proc.poll() is not None, 3)
                    self.assertNotEqual(self.proc.returncode, 0)
                    self.assertFalse([pid for pid in self.pids if running(pid)])
                    self.assertNotEqual(group, self.proc.pid)
                finally:
                    self.stop()
                    self.pids = []

    def test_plain_command_streams_both_channels_without_per_test_limit(self):
        (self.root / "plain.py").write_text("""
import sys, time
from pathlib import Path
print("stdout-marker", flush=True)
print("stderr-marker", file=sys.stderr, flush=True)
print("test_slow (probe.C.test_slow) ... ", file=sys.stderr, flush=True)
for _ in range(80):
    if Path("release").exists():
        break
    time.sleep(0.05)
print("tests=1")
""")
        self.start("python3 -I plain.py", single=1)
        self.wait_for(lambda: self.log.exists() and all(
            marker in self.log.read_text() for marker in ("stdout-marker", "stderr-marker")
        ), 2)
        time.sleep(1.2)
        self.assertIsNone(self.proc.poll())
        (self.root / "release").touch()
        self.assertEqual(self.proc.wait(timeout=4), 0, self.output.read_text())

    def test_single_timeout_reports_active_and_ten_slowest_with_seconds(self):
        tests = self.root / "tests"
        tests.mkdir()
        source = PROBE + "    def test_fast(self): pass\n"
        for index in range(10):
            source += f"    def test_done_{index}(self): time.sleep(0.12)\n"
        (tests / "test_sample.py").write_text(source)
        self.start("python3 -I -m unittest discover -s tests", total=15, single=1)
        worker = self.root / "worker"
        self.wait_for(lambda: worker.exists() and worker.read_text(), 6)
        self.pids = [int(worker.read_text())]
        self.wait_for(lambda: self.proc.poll() is not None, 4)
        output = self.output.read_text()
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertFalse(running(self.pids[0]), output)
        self.assertIn("full-suite failure", output)
        self.assertIn("test_stuck", output)
        seconds = r"0\.\d+\s*(?:s|秒)"
        for index in range(10):
            name = f"test_done_{index}"
            self.assertRegex(output, rf"{name}.*{seconds}|{seconds}.*{name}")
        self.assertNotRegex(output, rf"test_fast.*{seconds}|{seconds}.*test_fast")

    def start_nested(self, total, launcher=()):
        (self.root / "outer.py").write_text("""
import subprocess, sys
print("outer-marker", flush=True)
subprocess.run([sys.executable, "inner.py"])
""")
        (self.root / "inner.py").write_text("""
import os, signal, time
from pathlib import Path
for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM):
    signal.signal(sig, signal.SIG_IGN)
Path("ready.tmp").write_text(f"{os.getppid()} {os.getpid()}")
os.replace("ready.tmp", "ready")
time.sleep(9)
""")
        self.start("python3 -I outer.py", total=total, launcher=launcher)
        ready = self.root / "ready"
        self.wait_for(ready.exists, 4)
        self.pids = [int(pid) for pid in ready.read_text().split()]

    def test_closed_terminal_stops_nested_command(self):
        self.start_nested(total=30)
        os.killpg(self.proc.pid, signal.SIGHUP)
        self.wait_for(lambda: self.proc.poll() is not None, 4)
        self.assertNotEqual(self.proc.returncode, 0)
        self.assertEqual([pid for pid in self.pids if running(pid)], [])

    def test_killed_agent_stops_nested_command(self):
        agent = [sys.executable, "-I", "-c", "import subprocess, sys; subprocess.run(sys.argv[1:])"]
        for shell in ([], ["sh", "-c", '"$@"; exit $?', "sh"]):
            with self.subTest(shell=bool(shell)):
                (self.root / "ready").unlink(missing_ok=True)
                self.start_nested(total=30, launcher=[*agent, *shell])
                stat = Path(f"/proc/{self.pids[0]}/stat").read_text()
                self.pids.append(int(stat.rsplit(") ", 1)[1].split()[1]))
                try:
                    self.proc.kill()
                    self.proc.wait(timeout=2)
                    self.wait_for(lambda: not any(map(running, self.pids)), 4)
                finally:
                    self.stop()
                    self.pids = []

    def test_killed_agent_stops_nested_command_in_separate_shell_session(self):
        agent = "import subprocess, sys; subprocess.run(sys.argv[1:], start_new_session=True)"
        self.start_nested(total=30, launcher=[
            sys.executable, "-I", "-c", agent, "sh", "-c", '"$@"; exit $?', "sh",
        ])
        stat = Path(f"/proc/{self.pids[0]}/stat").read_text()
        self.pids.append(int(stat.rsplit(") ", 1)[1].split()[1]))
        self.proc.kill()
        self.proc.wait(timeout=2)
        self.wait_for(lambda: not any(map(running, self.pids)), 4)

    def test_plain_command_total_timeout_stops_nested_and_keeps_log(self):
        self.start_nested(total=2)
        self.wait_for(lambda: self.proc.poll() is not None, 5)
        output = self.output.read_text()
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertEqual([pid for pid in self.pids if running(pid)], [])
        self.assertIn("full-suite failure", output)
        self.assertIn("outer-marker", self.log.read_text())

    def start_stuck_suite(self, command, folder, total, single):
        source = PROBE
        for index in range(10):
            source += f"    def test_done_{index}(self): time.sleep(0.12)\n"
        (self.root / folder).mkdir(parents=True)
        (self.root / folder / "test_sample.py").write_text(source)
        self.start(command, total=total, single=single)
        worker = self.root / "worker"
        self.wait_for(lambda: worker.exists() and worker.read_text(), 6)
        self.pids = [int(worker.read_text())]

    def assert_stuck_report(self):
        self.wait_for(lambda: self.proc.poll() is not None, 5)
        output = self.output.read_text()
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertFalse(running(self.pids[0]), output)
        self.assertIn("full-suite failure", output)
        self.assertIn("test_stuck", output)
        seconds = r"\d+\.\d+\s*(?:s|秒)"
        for index in range(10):
            name = f"test_done_{index}"
            self.assertRegex(output, rf"{name}.*{seconds}|{seconds}.*{name}")

    def test_env_unset_warns_and_stops_worker_on_suite_timeout(self):
        (self.root / "test_sample.py").write_text(PROBE)
        self.start("env -u LANG python3 -I -m unittest discover", total=2, single=1)
        worker = self.root / "worker"
        self.wait_for(lambda: worker.exists() and worker.read_text(), 5)
        self.pids = [int(worker.read_text())]
        self.wait_for(lambda: self.proc.poll() is not None, 5)
        output = self.output.read_text()
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertFalse(running(self.pids[0]), output)
        self.assertIn("完整測試逾時", output)
        warning = "單一測試上限沒有啟用"
        for stream in (output, self.log.read_text()):
            self.assertIn(warning, stream.partition("\n")[0])
            for form in ("test-all", "python -m unittest", "env --", "env 名稱=值"):
                self.assertIn(form, stream)
        self.assertIn(warning, output.partition("\n")[2])

    def test_warning_appears_only_when_command_is_not_recognized(self):
        shutil.copy2(ROOT / "test-all", self.root)
        quick = "import unittest\nclass Quick(unittest.TestCase):\n    def test_ok(self): pass\n"
        (self.root / "test_quick.py").write_text(quick)
        for suite in ("herdr-tracks", "worktree-tools"):
            folder = self.root / suite / "tests"
            folder.mkdir(parents=True)
            (folder / "test_quick.py").write_text(quick)
        warning = "單一測試上限沒有啟用"
        unittest_command = "python3 -I -m unittest discover"
        for command in (
            "python3 -I test-all --jobs 1",
            unittest_command,
            f"env {unittest_command}",
            f"env -- {unittest_command}",
            f"env PROBE931=kept {unittest_command}",
        ):
            with self.subTest(command=command):
                self.start(command)
                code = self.proc.wait(timeout=8)
                output = self.output.read_text()
                self.assertEqual(code, 0, output)
                self.assertNotIn(warning, output)
                self.assertNotIn(warning, self.log.read_text())
        self.start(f"sh -c '{unittest_command}'")
        code = self.proc.wait(timeout=8)
        output = self.output.read_text()
        self.assertEqual(code, 0, output)
        self.assertIn("full-suite success", output)
        for stream in (output, self.log.read_text()):
            self.assertIn(warning, stream.partition("\n")[0])

    def test_single_timeout_with_env_prefix(self):
        (self.root / "test_sample.py").write_text(PROBE)
        for prefix in ("", "env "):
            with self.subTest(prefix=prefix):
                self.start(f"{prefix}python3 -I -m unittest discover", total=30, single=1)
                try:
                    self.wait_for(lambda: self.proc.poll() is not None, 6)
                    output = self.output.read_text()
                    self.assertNotEqual(self.proc.returncode, 0, output)
                    self.assertIn("full-suite failure", output)
                    self.assertIn("test_stuck", output)
                    self.assertIn("test_stuck", self.log.read_text())
                    self.log.unlink()
                finally:
                    self.stop()

    def test_single_timeout_with_env_assignment_keeps_variable(self):
        (self.root / "test_sample.py").write_text(
            PROBE + "    def test_first(self): Path('value').write_text(os.environ['PROBE931'])\n"
        )
        self.start("env PROBE931=kept python3 -I -m unittest discover", total=30, single=1)
        self.wait_for(lambda: self.proc.poll() is not None, 6)
        output = self.output.read_text()
        self.assertEqual((self.root / "value").read_text(), "kept")
        self.assertNotEqual(self.proc.returncode, 0, output)
        self.assertIn("full-suite failure", output)
        self.assertIn("test_stuck", output)
        self.assertFalse(running(int((self.root / "worker").read_text())), output)

    def test_total_timeout_reports_active_and_slowest(self):
        self.start_stuck_suite("python3 -I -m unittest discover -s tests", "tests", total=4, single=120)
        self.assert_stuck_report()

    def test_single_timeout_applies_to_test_all_workers(self):
        shutil.copy2(ROOT / "test-all", self.root)
        quick = self.root / "worktree-tools/tests"
        quick.mkdir(parents=True)
        (quick / "test_quick.py").write_text(
            "import unittest\nclass Quick(unittest.TestCase):\n    def test_ok(self): pass\n"
        )
        self.start_stuck_suite("python3 -I test-all --jobs 1", "herdr-tracks/tests", total=30, single=1)
        self.assert_stuck_report()

    def test_single_timeout_applies_with_combined_interpreter_flags(self):
        self.start_stuck_suite("python3 -IB -m unittest discover -s tests", "tests", total=30, single=1)
        self.assert_stuck_report()

    def test_single_timeout_with_attached_unittest_module(self):
        self.start_stuck_suite("python3 -Imunittest discover -s tests", "tests", total=30, single=1)
        self.assert_stuck_report()

    def test_single_timeout_with_module_flag_in_combined_options(self):
        self.start_stuck_suite("python3 -Im unittest discover -s tests", "tests", total=30, single=1)
        self.assert_stuck_report()

    def test_single_timeout_with_module_name_joined_to_flag(self):
        self.start_stuck_suite("python3 -munittest discover -s tests", "tests", total=30, single=1)
        self.assert_stuck_report()

    def test_single_timeout_applies_with_interpreter_option_value(self):
        self.start_stuck_suite("python3 -I -X utf8 -m unittest discover -s tests", "tests", total=30, single=1)
        self.assert_stuck_report()
