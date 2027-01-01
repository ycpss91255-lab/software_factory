import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
import unittest


USE = Path(__file__).resolve().parents[1] / "use"
PROBE = """
import os
from pathlib import Path
import time

Path('started').write_text(str(os.getpid()))
while Path('hold').exists():
    time.sleep(0.02)
"""


class LocalRoleLimitTest(unittest.TestCase):
    def launch(self, tree, timeout, limit=1, cores=None):
        tree.mkdir(exist_ok=True)
        config = tree / "config.toml"
        setting = f"[local_test]\nmax_parallel={limit}\n" if limit else ""
        config.write_text(setting + '[test]\ncommand=["python3", "-I"]\n')
        (tree / "test_probe.py").write_text(PROBE)
        log = tree / "output"
        machine = (f"import os; os.cpu_count = os.process_cpu_count = lambda: {cores}; "
                   f"os.sched_getaffinity = lambda pid: set(range({cores})); ") if cores else ""
        with log.open("w") as stream:
            process = subprocess.Popen(
                [sys.executable, "-I", "-c",
                 machine + "import sys; sys.path.insert(0, sys.argv.pop(1)); import role_remote; "
                 "role_remote.TIMEOUT = int(sys.argv.pop(1)); sys.exit(role_remote.main())",
                 str(USE), str(timeout), "--file", "test_probe.py"],
                cwd=tree, start_new_session=True, stdout=stream, stderr=subprocess.STDOUT,
                env=dict(os.environ, HERDR_TRACKS_WORKTREE=str(tree),
                         HERDR_TRACKS_CONFIG=str(config), HOME=str(tree.parent)))
        self.addCleanup(self.stop, process)
        return process

    def stop(self, process):
        try:
            os.killpg(process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        process.wait(timeout=5)

    def wait_for(self, process, tree, ready):
        deadline = time.monotonic() + 6
        while process.poll() is None and time.monotonic() < deadline:
            if ready():
                return
            time.sleep(0.02)
        self.fail((tree / "output").read_text() or "未觀察到預期進度")

    def test_workspaces_share_slot_until_exit_kill_or_timeout(self):
        for end in ("kill", "exit", "timeout"):
            with self.subTest(end=end):
                temp = tempfile.TemporaryDirectory()
                self.addCleanup(temp.cleanup)
                first = Path(temp.name) / "first"
                second = Path(temp.name) / "second"
                first.mkdir()
                (first / "hold").touch()
                holder = self.launch(first, 4 if end == "timeout" else 20)
                pid = first / "started"
                self.wait_for(holder, first, lambda: pid.exists() and pid.read_text())
                waiter = self.launch(second, 1)
                log = second / "output"
                self.wait_for(waiter, second, lambda: log.stat().st_size)
                self.assertRegex(log.read_text(), r"等待|排隊|waiting")
                self.assertRegex(log.read_text(), r"名額|上限|並行|slot|limit")
                time.sleep(1.3)
                self.assertIsNone(holder.poll())
                self.assertIsNone(waiter.poll())
                self.assertFalse((second / "started").exists())
                if end == "kill":
                    os.kill(int(pid.read_text()), signal.SIGKILL)
                elif end == "exit":
                    (first / "hold").unlink()
                code = holder.wait(timeout=6)
                if end == "timeout":
                    self.assertEqual(code, 124)
                elif end == "exit":
                    self.assertEqual(code, 0)
                else:
                    self.assertNotEqual(code, 0)
                self.assertEqual(waiter.wait(timeout=3), 0, log.read_text())
                self.assertTrue((second / "started").exists())

    def trees(self, *names):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        return [Path(temp.name) / name for name in names]

    def hold(self, tree, **options):
        tree.mkdir()
        (tree / "hold").touch()
        holder = self.launch(tree, 30, **options)
        pid = tree / "started"
        self.wait_for(holder, tree, lambda: pid.exists() and pid.read_text())
        return holder, int(pid.read_text())

    def assert_queued(self, tree, **options):
        waiter = self.launch(tree, 30, **options)
        self.wait_for(waiter, tree, lambda: (tree / "output").stat().st_size)
        time.sleep(0.5)
        self.assertIsNone(waiter.poll(), (tree / "output").read_text())
        self.assertFalse((tree / "started").exists())
        return waiter

    def test_distinct_homes_share_one_machine_slot(self):
        home_a, home_b = self.trees("home_a", "home_b")
        home_a.mkdir()
        home_b.mkdir()
        first, second = home_a / "first", home_b / "second"
        holder, _ = self.hold(first, limit=1)
        second.mkdir()
        (second / "hold").touch()
        waiter = self.launch(second, 30, limit=1)
        started = second / "started"
        log = second / "output"
        self.wait_for(waiter, second, lambda: started.exists() or log.stat().st_size)
        self.assertIsNone(holder.poll())
        self.assertFalse(started.exists(), "不同 HOME 的第二個測試在名額已滿時啟動")
        self.assertRegex(log.read_text(), r"名額|上限|並行|slot|limit")
        (first / "hold").unlink()
        self.assertEqual(holder.wait(timeout=6), 0)
        self.wait_for(waiter, second, started.exists)
        (second / "hold").unlink()
        self.assertEqual(waiter.wait(timeout=6), 0, log.read_text())

    def test_configured_limit_runs_that_many_then_queues(self):
        first, second, third = self.trees("first", "second", "third")
        self.hold(first, limit=2)
        holder, _ = self.hold(second, limit=2)
        waiter = self.assert_queued(third, limit=2)
        (second / "hold").unlink()
        self.assertEqual(holder.wait(timeout=6), 0)
        self.assertEqual(waiter.wait(timeout=6), 0, (third / "output").read_text())
        self.assertTrue((third / "started").exists())

    def test_default_limit_follows_core_count(self):
        for cores in (1, 64):
            with self.subTest(cores=cores):
                first, second = self.trees("first", "second")
                holder, _ = self.hold(first, limit=None, cores=cores)
                if cores == 1:
                    waiter = self.assert_queued(second, limit=None, cores=cores)
                    (first / "hold").unlink()
                    self.assertEqual(holder.wait(timeout=6), 0)
                else:
                    waiter = self.launch(second, 30, limit=None, cores=cores)
                self.assertEqual(waiter.wait(timeout=6), 0, (second / "output").read_text())
                self.assertTrue((second / "started").exists())
                if cores == 64:
                    self.assertIsNone(holder.poll())

    def test_killed_entry_releases_slot_without_exceeding_limit(self):
        first, second = self.trees("first", "second")
        holder, probe = self.hold(first)
        waiter = self.assert_queued(second)
        os.kill(holder.pid, signal.SIGKILL)
        holder.wait(timeout=5)
        deadline = time.monotonic() + 1.5
        while time.monotonic() < deadline and not (second / "started").exists():
            time.sleep(0.02)
        if (second / "started").exists():
            self.assertFalse(self.running(probe), "前一個測試仍在執行，等待者已取得名額")
        elif self.running(probe):
            os.kill(probe, signal.SIGKILL)
        self.assertEqual(waiter.wait(timeout=6), 0, (second / "output").read_text())
        self.assertTrue((second / "started").exists())

    def running(self, pid):
        try:
            state = Path(f"/proc/{pid}/stat").read_text().rpartition(")")[2].split()[0]
        except (FileNotFoundError, ProcessLookupError):
            return False
        return state not in ("Z", "X")
