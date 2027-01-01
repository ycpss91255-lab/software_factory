import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


ENTRY = Path(__file__).resolve().parents[1] / "use" / "role_test.py"
SSH = r"""#!/usr/bin/env python3
import os
from pathlib import Path
import shlex
import signal
import sys
import tarfile
import time

base = Path(__file__).parent
mode = (base / "mode").read_text()
if "-G" in sys.argv:
    print("hostname runner\nuser fixture")
    sys.exit(0)
if mode == "offline":
    print("Connection refused", file=sys.stderr)
    sys.exit(255)
cmd = sys.argv[-1]
if cmd == "sh -s":
    sys.stdin.buffer.read()
    print("cpu_cores=8\nload_1m=0\nmem_total_kb=33554432\nmem_available_kb=30000000\ndocker=1\nprobe_ok=1")
elif cmd.startswith("sh -c "):
    args = shlex.split(cmd)
    record = base / "run"
    if record.exists() and args[-1] == record.read_text():
        (base / "verified").touch()
        if mode == "residue":
            print("RESIDUE_DIR=" + args[-1])
            sys.exit(1)
    elif len(args) > 12:
        record.write_text(args[5])
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            for item in archive:
                if item.name in ("tests/test_sample.py", "value", "ignored"):
                    (base / Path(item.name).name).write_bytes(archive.extractfile(item).read())
        (base / "args").write_text(" ".join(args[12:]))
        if mode == "interrupt":
            os.kill(os.getppid(), signal.SIGINT)
            time.sleep(5)
        print("遠端輸出", end="")
        print("remote stderr", file=sys.stderr)
        sys.exit({"fail": 1, "timeout": 124}.get(mode, 0))
"""


class RemoteRoleTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.tree = self.base / "tree"
        (self.tree / "tests").mkdir(parents=True)
        (self.tree / "value").write_text("original")
        (self.tree / ".gitignore").write_text("ignored\n")
        for args in (["init", "-q"], ["add", "."]):
            subprocess.run(["git", *args], cwd=self.tree, check=True)
        (self.tree / "value").write_text("modified")
        (self.tree / "ignored").write_text("private")
        self.sample = self.tree / "tests/test_sample.py"
        self.sample.write_text("from pathlib import Path\nPath('local-execution').touch()\n")
        ssh = self.base / "ssh"
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        self.config = self.base / "config.toml"
        self.config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                               'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')

    def invoke(self, mode):
        (self.base / "mode").write_text(mode)
        self.assertTrue(ENTRY.is_file(), "缺少角色遠端測試入口 role_test.py")
        result = subprocess.run(
            [sys.executable, "-I", str(ENTRY), "--file", "tests/test_sample.py", "-k", "chosen"],
            cwd=self.tree, capture_output=True, text=True, timeout=15,
            env={"PATH": str(self.base) + os.pathsep + os.defpath,
                 "HERDR_TRACKS_CONFIG": str(self.config), "HERDR_TRACKS_WORKTREE": str(self.tree)})
        self.assertFalse((self.tree / "local-execution").exists())
        return result

    def test_remote_success(self):
        result = self.invoke("pass")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((result.stdout, result.stderr), ("遠端輸出", "remote stderr\n"))
        self.assertTrue((self.base / "verified").exists())

    def test_remote_failure(self):
        result = self.invoke("fail")
        self.assertEqual(result.returncode, 1)
        self.assertEqual((result.stdout, result.stderr), ("遠端輸出", "remote stderr\n"))
        self.assertTrue((self.base / "verified").exists())

    def test_remote_selection_and_snapshot(self):
        result = self.invoke("pass")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.base / "test_sample.py").read_bytes(), self.sample.read_bytes())
        self.assertEqual((self.base / "value").read_text(), "modified")
        self.assertFalse((self.base / "ignored").exists())
        command = (self.base / "args").read_text()
        self.assertIn("test_sample.py", command)
        self.assertIn("tests", command)
        self.assertIn("-k chosen", command)

    def test_remote_offline(self):
        result = self.invoke("offline")
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertRegex(result.stderr, "Connection refused|連線失敗|無法連線")
        self.assertFalse((self.base / "run").exists())

    def test_remote_timeout(self):
        result = self.invoke("timeout")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.base / "verified").exists(), result.stderr)

    def test_remote_interrupt(self):
        result = self.invoke("interrupt")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.base / "verified").exists(), result.stderr)

    def test_remote_residue(self):
        result = self.invoke("residue")
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue((self.base / "verified").exists(), result.stderr)
