import json
import os
import shlex
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


ENTRY = Path(__file__).resolve().parents[1] / "use" / "role_remote.py"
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
        if mode == "execute":
            import subprocess
            with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
                archive.extractall(base / "remote", filter="data")
            sys.exit(subprocess.run(args[12:], cwd=base / "remote", stdin=subprocess.DEVNULL).returncode)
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
        sys.exit({"fail": 1, "timeout": 124, "dropped": 255}.get(mode, 0))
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

    def invoke(self, mode, assigned=True):
        (self.base / "mode").write_text(mode)
        env = {"PATH": str(self.base) + os.pathsep + os.defpath, "HERDR_TRACKS_CONFIG": str(self.config)}
        if assigned:
            env["HERDR_TRACKS_WORKTREE"] = str(self.tree)
        self.assertTrue(ENTRY.is_file(), "缺少角色遠端測試入口 role_remote.py")
        result = subprocess.run(
            [sys.executable, "-I", str(ENTRY), "--file", "tests/test_sample.py", "-k", "chosen"],
            cwd=self.tree, capture_output=True, text=True, timeout=15, env=env)
        self.assertFalse((self.tree / "local-execution").exists())
        return result

    def test_tester_redirect_from_other_repo(self):
        ws = self.base
        tree = ws / "worktree/1227/example"
        tree.parent.mkdir(parents=True)
        self.tree.rename(tree)
        src = ws / "src"
        (src / "tests").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=src, check=True)
        sample = "tests/test_sample.py"
        (src / sample).write_text("origin = 'src'\n")
        (ws / "mode").write_text("pass")
        box = ws / ".box"
        box.mkdir()
        app = ws / ".herdr-tracks/app"
        app.parent.mkdir()
        app.symlink_to(ENTRY.parents[1], target_is_directory=True)
        agent = "sf-i1227-tester"
        scope = ["python3", "-I", str(app / "hooks/edit_scope_guard.py"), "--role", "tester",
                 "--worktree", str(tree), "--box", str(box), "--ws", str(ws), "--agent", agent]
        command = f"cd {tree} && python3 -I -m unittest discover -s tests -p test_sample.py"
        for vendor in ("claude", "agy"):
            with self.subTest(vendor=vendor):
                (tree / sample).write_text(f"origin = 'issue-{vendor}'\n")
                env = {"PATH": str(ws) + os.pathsep + os.defpath, "HERDR_TRACKS_AGENT": "1",
                       "HERDR_TRACKS_ISSUE": "1227", "HERDR_TRACKS_AGENT_NAME": agent,
                       "HERDR_TRACKS_WS": str(ws), "HERDR_TRACKS_CONFIG": str(self.config)}
                if vendor == "agy":
                    env["HERDR_TRACKS_EDIT_GUARD"] = shlex.join(scope)
                    hook = ["python3", "-I", app / "hooks/gh_explicit_account.py", "--agy"]
                    payload = {"hookEventName": "PreToolUse", "cwd": str(src),
                               "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
                else:
                    hook = scope
                    payload = {"hook_event_name": "PreToolUse", "cwd": str(src),
                               "tool_name": "Bash", "tool_input": {"command": command}}
                result = subprocess.run(hook, cwd=src, env=env, input=json.dumps(payload),
                                        capture_output=True, text=True, timeout=15)
                if vendor == "agy":
                    self.assertEqual(result.returncode, 0, result.stderr)
                    response = json.loads(result.stdout)
                    self.assertEqual(response["decision"], "deny")
                    reason = response["reason"]
                else:
                    self.assertEqual(result.returncode, 2, result.stderr)
                    reason = result.stderr
                replacement = reason.split("請改用：", 1)[-1].split("（#1227）")[0].strip()
                self.assertIn("role_remote.py", replacement)
                run = subprocess.run(["sh", "-c", replacement], cwd=src, env=env,
                                     capture_output=True, text=True, timeout=15)
                self.assertEqual(run.returncode, 0, (replacement, run.stderr))
                self.assertEqual((ws / "test_sample.py").read_text(), (tree / sample).read_text())

    def test_tester_redirect_absolute_target(self):
        ws = self.base
        tree = ws / "worktree/1227/example"
        tree.parent.mkdir(parents=True)
        self.tree.rename(tree)
        src = ws / "src"
        (src / "tests").mkdir(parents=True)
        subprocess.run(["git", "init", "-q"], cwd=src, check=True)
        sample = "tests/test_sample.py"
        (src / sample).write_text("origin = 'src'\n")
        (ws / "mode").write_text("pass")
        box = ws / ".box"
        box.mkdir()
        app = ws / ".herdr-tracks/app"
        app.parent.mkdir()
        app.symlink_to(ENTRY.parents[1], target_is_directory=True)
        agent = "sf-i1227-tester"
        scope = ["python3", "-I", str(app / "hooks/edit_scope_guard.py"), "--role", "tester",
                 "--worktree", str(tree), "--box", str(box), "--ws", str(ws), "--agent", agent]
        env = {"PATH": str(ws) + os.pathsep + os.defpath, "HERDR_TRACKS_AGENT": "1",
               "HERDR_TRACKS_ISSUE": "1227", "HERDR_TRACKS_AGENT_NAME": agent,
               "HERDR_TRACKS_WS": str(ws), "HERDR_TRACKS_CONFIG": str(self.config),
               "HERDR_TRACKS_EDIT_GUARD": shlex.join(scope)}

        def denial(vendor, command):
            if vendor == "agy":
                hook = ["python3", "-I", app / "hooks/gh_explicit_account.py", "--agy"]
                payload = {"hookEventName": "PreToolUse", "cwd": str(src),
                           "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
            else:
                hook = scope
                payload = {"hook_event_name": "PreToolUse", "cwd": str(src),
                           "tool_name": "Bash", "tool_input": {"command": command}}
            result = subprocess.run(hook, cwd=src, env=env, input=json.dumps(payload),
                                    capture_output=True, text=True, timeout=15)
            if vendor == "agy":
                self.assertEqual(result.returncode, 0, result.stderr)
                response = json.loads(result.stdout or "{}")
                return response["reason"] if response.get("decision") == "deny" else ""
            self.assertIn(result.returncode, (0, 2), result.stderr)
            return result.stderr if result.returncode else ""

        command = f"python3 -I -m unittest discover -s {tree}/tests -p test_sample.py"
        for vendor in ("claude", "agy"):
            with self.subTest(vendor=vendor):
                (tree / sample).write_text(f"origin = 'issue-{vendor}'\n")
                reason = denial(vendor, command)
                replacement = reason.split("請改用：", 1)[-1].split("（#1227）")[0].strip()
                self.assertIn("role_remote.py", replacement)
                self.assertEqual(denial(vendor, replacement), "", replacement)
                run = subprocess.run(["sh", "-c", replacement], cwd=src, env=env,
                                     capture_output=True, text=True, timeout=15)
                self.assertEqual(run.returncode, 0, (replacement, run.stderr))
                self.assertEqual((ws / "test_sample.py").read_text(), (tree / sample).read_text())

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

    def test_remote_current_worktree(self):
        result = self.invoke("pass", assigned=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((result.stdout, result.stderr), ("遠端輸出", "remote stderr\n"))
        self.assertEqual((self.base / "value").read_text(), "modified")
        self.assertTrue((self.base / "verified").exists())

    def test_remote_filtered_execution(self):
        self.sample.write_text(
            "from pathlib import Path\n"
            "import unittest\n\n\n"
            "class Sample(unittest.TestCase):\n"
            "    def test_chosen(self):\n"
            "        print('chosen', Path('extra/new').read_text(), Path('ignored').exists())\n"
            "        self.assertEqual(Path('value').read_text(), 'modified')\n\n"
            "    def test_other(self):\n"
            "        print('unselected')\n")
        (self.tree / "extra").mkdir()
        (self.tree / "extra/new").write_text("untracked")
        for value, code, marker in (("modified", 0, "OK"), ("broken", 1, "AssertionError: 'broken' != 'modified'")):
            with self.subTest(value=value):
                (self.tree / "value").write_text(value)
                for name in ("remote", "run", "verified"):
                    path = self.base / name
                    shutil.rmtree(path) if path.is_dir() else path.unlink(missing_ok=True)
                result = self.invoke("execute")
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(result.stdout, "chosen untracked False\n")
                self.assertIn("Ran 1 test in ", result.stderr)
                self.assertIn(marker, result.stderr)
                self.assertTrue((self.base / "verified").exists())

    def test_remote_offline(self):
        result = self.invoke("offline")
        self.assertEqual(result.returncode, 75, result.stderr)
        self.assertRegex(result.stderr, "Connection refused|連線失敗|無法連線")
        self.assertFalse((self.base / "run").exists())

    def test_remote_disconnect_during_run(self):
        result = self.invoke("dropped")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, "連線")
        self.assertTrue((self.base / "verified").exists(), result.stderr)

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
