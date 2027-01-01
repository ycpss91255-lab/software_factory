import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest

import _paths


class Probe(unittest.TestCase):
    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.tree, text=True).strip()

    def test_run_at_head_and_discard_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp).resolve()
            box = ws / ".box"
            box.mkdir()
            self.tree = ws / "worktree/1/x"
            self.tree.mkdir(parents=True)
            self.git("init", "-q")
            file = self.tree / "data"
            for value in ("selected", "latest"):
                file.write_text(value)
                self.git("add", "data")
                self.git("-c", "user.name=test", "-c", "user.email=test@example.org",
                         "commit", "-qm", value)
            head = self.git("rev-parse", "HEAD")
            file.write_text("dirty")
            script = Path(__file__).resolve().parents[1] / "tools/probe.py"
            self.assertTrue(script.is_file(), "缺少反例執行入口 tools/probe.py")
            cmd = [sys.executable, "-I", script, "--worktree", self.tree,
                   "--head", self.git("rev-parse", "HEAD^"), "--timeout", "2"]
            source = """import os, time
from pathlib import Path
assert Path("data").read_text() == "selected"
assert not {"GH_TOKEN", "GITHUB_TOKEN"} & os.environ.keys()
Path("data").write_text("changed")
print(Path.cwd(), flush=True)
"""
            for case, code in (("pass", 0), ("raise SystemExit(7)", 7),
                               ("raise ValueError('bad')", None), ("time.sleep(30)", None),
                               ("interrupt", None)):
                with self.subTest(case=case):
                    env = dict(os.environ, GH_TOKEN="dummy", GITHUB_TOKEN="dummy",
                               HERDR_TRACKS_BOX=str(box), HERDR_TRACKS_WS=str(ws))
                    with subprocess.Popen(cmd, cwd=self.tree, env=env, text=True,
                                          stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                          stderr=subprocess.STDOUT) as proc:
                        try:
                            end = "time.sleep(30)" if case == "interrupt" else case
                            if case == "interrupt":
                                import select
                                proc.stdin.write(source + end)
                                proc.stdin.close()
                                proc.stdin = None
                                self.assertTrue(select.select([proc.stdout], [], [], 5)[0])
                                first = proc.stdout.readline()
                                proc.send_signal(signal.SIGINT)
                                output = first + proc.communicate(timeout=5)[0]
                            else:
                                output = proc.communicate(source + end, timeout=8)[0]
                        finally:
                            if proc.poll() is None:
                                proc.kill()
                    if code is None:
                        self.assertNotEqual(proc.returncode, 0, output)
                    else:
                        self.assertEqual(proc.returncode, code, output)
                    self.assertTrue(any(str(box) + "/" in line for line in output.splitlines()), output)
                    self.assertEqual(list(box.iterdir()), [])
                    self.assertEqual(self.git("rev-parse", "HEAD"), head)
                    self.assertEqual(file.read_text(), "dirty")
                    self.assertEqual(self.git("status", "--porcelain"), "M data")
