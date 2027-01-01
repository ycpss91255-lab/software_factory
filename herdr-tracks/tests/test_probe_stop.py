import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "tools/probe.py"


class ProbeStop(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.ws = Path(folder.name).resolve()
        self.box = self.ws / ".box"
        self.box.mkdir()
        self.tree = self.ws / "worktree/1/x"
        self.tree.mkdir(parents=True)
        self.git("init", "-q")
        self.git("-c", "user.name=test", "-c", "user.email=test@example.org",
                 "commit", "-q", "--allow-empty", "-m", "base")

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.tree, text=True).strip()

    def start(self, source, timeout, **extra):
        self.assertTrue(SCRIPT.is_file(), "缺少反例執行入口 tools/probe.py")
        env = dict(os.environ, HERDR_TRACKS_BOX=str(self.box), HERDR_TRACKS_WS=str(self.ws), **extra)
        proc = subprocess.Popen([sys.executable, "-I", SCRIPT, "--worktree", self.tree,
                                 "--head", self.git("rev-parse", "HEAD"), "--timeout", timeout],
                                cwd=self.tree, env=env, text=True, stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        self.addCleanup(proc.stdout.close)
        self.addCleanup(proc.wait)
        self.addCleanup(proc.kill)
        proc.stdin.write(source)
        proc.stdin.close()
        proc.stdin = None
        return proc

    def finish(self, proc):
        try:
            return proc.communicate(timeout=10)[0]
        except subprocess.TimeoutExpired:
            self.fail("反例或它啟動的程式仍在執行")

    def test_terminate_discards_copy(self):
        proc = self.start("import time\nprint('ready', flush=True)\ntime.sleep(20)\n", "15")
        self.assertEqual(proc.stdout.readline().strip(), "ready")
        proc.send_signal(signal.SIGTERM)
        output = self.finish(proc)
        self.assertNotEqual(proc.returncode, 0, output)
        self.assertEqual(list(self.box.iterdir()), [])

    def test_timeout_stops_started_programs(self):
        proc = self.start("import subprocess, sys, time\n"
                          "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(20)'])\n"
                          "time.sleep(20)\n", "1")
        output = self.finish(proc)
        self.assertNotEqual(proc.returncode, 0, output)
        self.assertEqual(list(self.box.iterdir()), [])

    def test_enterprise_tokens_are_removed(self):
        names = ("GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
        proc = self.start(f"import os\nprint(sorted(set({names}) & set(os.environ)))\n", "5",
                          **dict.fromkeys(names, "dummy"))
        output = self.finish(proc)
        self.assertEqual(proc.returncode, 0, output)
        self.assertIn("[]", output.splitlines())
