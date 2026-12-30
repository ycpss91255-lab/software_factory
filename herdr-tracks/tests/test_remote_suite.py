import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest

import _paths
import test_preflight as fixtures
import preflight
import test_suite_integration as suite


REMOTE = dict(ssh_target="runner", tmp_dir="/tmp/suites", max_parallel=16,
              tmpfs_mb=1024, memory_mb=512)

SSH = """#!/usr/bin/env python3
import os
from pathlib import Path
import re
import signal
import sys

root = Path(__file__).parent
if "-G" in sys.argv:
    if sys.argv[-1] == "suite-alias":
        if "-F" in sys.argv:
            print("user defaultacct")
            print("hostname suite-alias")
        else:
            print("user aliasacct")
            print("hostname 192.0.2.37")
        sys.exit(0)
    if sys.argv[-1] == "ssh://fixture%20surname@node.invalid":
        print("user fixture surname")
        print("hostname node.invalid")
        sys.exit(0)
    if (root / "mode").read_text() == "parser-timeout":
        import time
        time.sleep(12)
    os.environ["PATH"] = os.environ["PATH"].removeprefix(str(root) + os.pathsep)
    os.execvp("ssh", ["ssh", *sys.argv[1:]])
(root / "contacted").touch()
mode = (root / "mode").read_text()
if re.search(r"(?m)^\\s*mkdir\\s", sys.argv[-1]) or "suite.py" in sys.argv[-1]:
    (root / "started").touch()
private = mode.startswith("private-")
account = (root / "remote-account").read_text()
target = account + "@node.invalid" if private else "runner"
details = ""
if mode == "case-offline":
    if "suite-alias" in sys.argv:
        print("Connection refused: aliasacct at 192.0.2.37", file=sys.stderr)
        sys.exit(255)
    if "ssh://fixture%20surname@node.invalid" in sys.argv:
        print("Connection refused: fixture surname", file=sys.stderr)
        sys.exit(255)
    if (root / "destination").read_text() not in sys.argv:
        sys.exit("unexpected target")
    if "fixture%61cct" in (root / "destination").read_text():
        print("fixture%61cct FIXTURE%61CCT", file=sys.stderr)
    print("Connection refused: node.invalid FIXTUREACCT fixtureacct", file=sys.stderr)
    sys.exit(255)
if target not in sys.argv or os.getenv("GH_TOKEN"):
    sys.exit("unexpected target or credential")
cores = "16"
if mode == "key-error":
    print("Identity file", "~/fixture-key", sys.argv[sys.argv.index("-i") + 1], file=sys.stderr)
    sys.exit(255)
if mode == "physical":
    if "suite.py" in sys.argv[-1]:
        import shlex
        run = shlex.split(sys.argv[-1])[5]
        print("destination", run, os.path.realpath(run), os.path.realpath(os.path.dirname(run)))
        mode = "0"
    elif "pwd -P" in sys.argv[-1]:
        os.execl("/bin/sh", "sh", "-c", sys.argv[-1])
if (root / "remote-path").exists():
    import shutil
    path = (root / "remote-path").read_text()
    if not any(shutil.which(tool, path=path) for tool in ("getconf", "nproc")):
        cores = ""
    if mode.startswith("without-"):
        if "command -v" in sys.argv[-1]:
            os.environ["PATH"] = path
            os.execl("/bin/sh", "sh", "-c", sys.argv[-1])
        mode = "0"
if private:
    mode = mode.removeprefix("private-")
    details = f"{target} node.invalid {account} /tmp/suites"
    if mode == "offline":
        print("Connection refused", details, file=sys.stderr)
        sys.exit(255)
    if "suite.py" in sys.argv[-1]:
        import shlex
        run = shlex.split(sys.argv[-1])[5]
        (root / "run-path").write_text(run)
        print("destination", details, run)
        if mode == "7":
            print("Traceback (most recent call last):", file=sys.stderr)
        print("File", run + "/suite.py", details, file=sys.stderr)
        if mode == "residue":
            sys.exit(0)
    elif mode == "residue" and (root / "run-path").exists():
        print("cleanup denied", details, file=sys.stderr)
        sys.exit(1)
if mode == "residue":
    if "suite.py" in sys.argv[-1]:
        (root / "run-path").touch()
    elif (root / "run-path").exists():
        print("cleanup denied", file=sys.stderr)
        sys.exit(1)
if mode == "offline":
    print("Connection refused", file=sys.stderr)
    sys.exit(255)
if mode == "blocked" and "suite.py" in sys.argv[-1]:
    import select
    import time
    select.select([0], [], [])
    (root / "sending").touch()
    time.sleep(8)
    sys.exit(255)
if mode in ("archive", "untracked") and "suite.py" in sys.argv[-1]:
    import tarfile
    with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
        for entry in archive:
            if mode == "untracked" and entry.isfile():
                if entry.name == ".env" or b"fixture-secret-937" in archive.extractfile(entry).read():
                    (root / "secret-uploaded").touch()
            if entry.name == "suite.py":
                print("owner-present", bool(entry.uname), bool(entry.gname))
    sys.exit(0)
data = os.read(0, 65536) if "suite.py" in " ".join(sys.argv) else sys.stdin.buffer.read()
if b"probe_ok=" in data:
    load = "22" if mode.startswith("loaded") else "0"
    memory = {"busy": "0", "loaded-small": "2097152"}.get(mode, "30000000")
    print("cpu_cores=" + cores, "load_1m=" + load, "mem_total_kb=33554432",
          "mem_available_kb=" + memory,
          "docker=1", "probe_ok=1", sep="\\n")
elif mode == "missing":
    print("mount: command not found", details, file=sys.stderr)
    sys.exit(127)
elif "suite.py" in " ".join(sys.argv) or re.search(rb"suite\\.py(?!\\0)", data):
    if mode.startswith("loaded"):
        import shlex
        print("workers", shlex.split(sys.argv[-1])[9])
        mode = "0"
    print("remote-output", flush=True)
    if mode.startswith("no-") or mode in ("cleanup", "residue"):
        sys.exit(0)
    if mode == "killed":
        os.kill(os.getpid(), signal.SIGKILL)
    if mode == "dropped":
        print("Connection closed by remote host", file=sys.stderr)
        sys.exit(255)
    if mode == "empty":
        sys.exit(0)
    print("Ran 17 tests in 0.1s", file=sys.stderr)
    sys.exit(int(mode))
elif mode == "cleanup" and "python3 -I -c" in sys.argv[-1]:
    print("cleanup denied", details, file=sys.stderr)
    sys.exit(1)
elif mode.startswith("no-") and "command -v" in sys.argv[-1]:
    os.environ["PATH"] = (root / "remote-path").read_text()
    os.execl("/bin/sh", "sh", "-c", sys.argv[-1])
"""


class RemoteSuite(unittest.TestCase):
    def execute(self, mode, account="fixtureacct", direct=False, **overrides):
        root = Path(_paths.tmpdir())
        repo = root / "repo"
        repo.mkdir()
        env = dict(os.environ, HOME=str(root), GIT_CONFIG_NOSYSTEM="1")
        for key in list(env):
            if key.startswith("GIT_") and key != "GIT_CONFIG_NOSYSTEM":
                del env[key]

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()

        git("init", "-q")
        git("config", "user.name", "fixture")
        git("config", "user.email", "fixture@example.invalid")
        (repo / "suite.py").write_text("print('local-output')\nprint('tests=3')\n")
        git("add", "suite.py")
        if mode == "blocked":
            (repo / "payload").write_bytes(bytes(4 << 20))
            git("add", "payload")
        git("commit", "-qm", "fixture")
        if mode == "untracked":
            (repo / ".env").write_text("TOKEN=fixture-secret-937\n")
            self.assertIn("?? .env", git("status", "--porcelain"))
        head = git("rev-parse", "HEAD")
        for name, source in (("gh", suite.GH), ("ssh", SSH)):
            if mode == "absent-ssh" and name == "ssh":
                continue
            tool = root / name
            tool.write_text(source)
            tool.chmod(0o755)
        (root / "account.json").write_text(json.dumps([head, "fin-acct"]))
        log = root / "statuses.json"
        log.write_text("[]")
        (root / "mode").write_text(mode)
        (root / "remote-account").write_text(account)
        if mode.startswith(("no-", "without-")):
            (root / "remote-path").write_text(RemotePreflight.remote_path(mode.split("-", 1)[1]))
        config = root / "config.toml"
        settings = dict(REMOTE, **overrides)
        if mode == "bad-target":
            settings["ssh_target"] = "fixture@"
        if mode == "case-offline":
            (root / "destination").write_text(settings["ssh_target"])
        if mode.startswith("private-"):
            settings["ssh_target"] = account + "@node.invalid"
        config.write_text('[forge]\nfull_suite_command = "python3 -I suite.py"\n[remote_test]\n' +
                          "".join(f"{key} = {json.dumps(value)}\n" for key, value in settings.items()))
        env["PATH"] = str(root) + os.pathsep + env["PATH"]
        if mode == "absent-ssh":
            (root / "python3").symlink_to(sys.executable)
            (root / "git").symlink_to(shutil.which("git"))
            env["PATH"] = str(root)
        command = [sys.executable, "-I", Path(_paths.__file__).resolve().parents[1] /
                                 "use/full_suite.py", "--worktree", repo, "--config", config,
                                 "--pr", "12", "--account", "fin-acct", "--head", head]
        if direct:
            command = [sys.executable, "-I", command[2].with_name("remote_suite.py"), "--worktree", repo,
                       "--config", config, "--", "python3", "-I", "suite.py"]
        if mode == "blocked":
            with subprocess.Popen(command, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                                  text=True) as proc:
                deadline = time.monotonic() + 10
                while not (root / "sending").exists():
                    if proc.poll() is not None or time.monotonic() >= deadline:
                        proc.kill()
                        self.fail("SSH 未收到封存檔")
                    time.sleep(0.02)
                start = time.monotonic()
                proc.terminate()
                out, err = proc.communicate(timeout=15)
                self.assertLess(time.monotonic() - start, 5, "中斷等待 SSH 自行退出")
                result = subprocess.CompletedProcess(command, proc.returncode, out, err)
        else:
            result = subprocess.run(command, env=env, capture_output=True, text=True, timeout=20)
        self.assertNotIn("local-output", result.stdout)
        if mode == "invalid-target":
            self.assertFalse((root / "contacted").exists(), "無效的 ssh_target 仍嘗試連線")
        if mode == "untracked":
            self.assertFalse((root / "secret-uploaded").exists(), "SSH 收到未追蹤的 .env 或假 token")
        if mode.startswith("no-"):
            self.assertFalse((root / "started").exists(), "缺工具仍送出建立目錄或執行測試的指令")
        if mode.startswith("private-") and mode[8:] not in ("offline", "missing", "cleanup"):
            self.assertNotIn(Path((root / "run-path").read_text()).name, result.stdout + result.stderr)
        return result, json.loads(log.read_text()), head

    def test_remote_output_privacy(self):
        for mode, state, marker in (("0", "success", "Ran 17 tests"),
                                    ("7", "failure", "Traceback"),
                                    ("offline", "error", "Connection refused"),
                                    ("residue", "error", "cleanup denied")):
            with self.subTest(mode=mode):
                result, rows, _ = self.execute("private-" + mode)
                self.assertEqual(rows[0]["state"], state)
                self.assertIn(marker, result.stderr)
                if state == "error":
                    self.assertNotEqual(result.returncode, 0)
                else:
                    self.assertEqual(result.returncode, int(mode))
                    self.assertIn("tests=17", rows[0]["description"])
                    self.assertIn("destination 遠端測試機", result.stdout)
                output = result.stdout + result.stderr + json.dumps(rows)
                for value in ("fixtureacct@node.invalid", "fixtureacct", "node.invalid", REMOTE["tmp_dir"]):
                    self.assertNotIn(value, output)

    def test_remote_error_privacy(self):
        for mode, marker in (("missing", "mount: command not found"),
                             ("cleanup", "cleanup denied"),
                             ("dropped", "Connection closed")):
            with self.subTest(mode=mode):
                result, rows, _ = self.execute("private-" + mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(rows[0]["state"], "error")
                self.assertIn(marker, result.stderr)
                output = result.stdout + result.stderr + json.dumps(rows)
                for value in ("fixtureacct", "node.invalid", REMOTE["tmp_dir"]):
                    self.assertNotIn(value, output)

    def test_case_and_uri_privacy(self):
        for target in ("fixtureacct@NODE.INVALID", "ssh://fixtureacct@node.invalid:2222"):
            with self.subTest(target=target):
                result, _, _ = self.execute("case-offline", direct=True, ssh_target=target)
                self.assertNotEqual(result.returncode, 0)
                output = result.stdout + result.stderr
                self.assertRegex(output, "連線|Connection refused")
                self.assertNotRegex(output.lower(), r"node\.invalid|fixtureacct")
        for direct in (False, True):
            with self.subTest(direct=direct):
                target = "ssh://fixture%61cct@node.invalid:2222"
                result, _, _ = self.execute("case-offline", direct=direct, ssh_target=target)
                self.assertNotEqual(result.returncode, 0)
                output = result.stdout + result.stderr
                self.assertIn("Connection refused", output)
                self.assertNotRegex(output.lower(), r"node\.invalid|fixture%61cct|fixtureacct")

    def test_spaced_user_privacy(self):
        for direct in (False, True):
            with self.subTest(direct=direct):
                target = "ssh://fixture%20surname@node.invalid"
                result, rows, _ = self.execute("case-offline", direct=direct, ssh_target=target)
                self.assertNotEqual(result.returncode, 0)
                output = result.stdout + result.stderr + json.dumps(rows)
                self.assertIn("Connection refused", output)
                self.assertNotRegex(output.lower(), r"fixture|surname")

    def test_ssh_alias_privacy(self):
        for direct in (False, True):
            with self.subTest(direct=direct):
                target = "suite-alias"
                result, rows, _ = self.execute("case-offline", direct=direct, ssh_target=target)
                self.assertNotEqual(result.returncode, 0)
                output = result.stdout + result.stderr + json.dumps(rows)
                self.assertIn("Connection refused", output)
                self.assertNotRegex(output.lower(), r"192\.0\.2\.37|aliasacct")

    def test_path_alias_privacy(self):
        with self.subTest(kind="normalized"):
            result, _, _ = self.execute("private-offline", direct=True, tmp_dir="/tmp//./suites/")
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Connection refused", result.stderr)
            self.assertNotIn("/tmp/suites", result.stdout + result.stderr)
        with self.subTest(kind="physical"):
            base = Path(_paths.tmpdir())
            actual = base / "physical"
            actual.mkdir()
            link = base / "alias"
            link.symlink_to(actual)
            result, _, _ = self.execute("physical", direct=True, tmp_dir=str(link))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("destination 遠端執行目錄 遠端執行目錄 遠端暫存目錄", result.stdout)
            self.assertNotIn(str(base), result.stdout + result.stderr)

    def test_absent_alias_privacy(self):
        base = Path(_paths.tmpdir())
        actual = base / "physical"
        actual.mkdir()
        (base / "alias").symlink_to(actual)
        result, _, _ = self.execute("physical", direct=True, tmp_dir=f"{base}//alias/./suites/")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("destination 遠端執行目錄 遠端執行目錄 遠端暫存目錄", result.stdout)
        self.assertNotIn(str(base), result.stdout + result.stderr)

    def test_key_path_privacy(self):
        result, _, _ = self.execute("key-error", direct=True, ssh_key="~/fixture-key")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Identity file 本機金鑰 本機金鑰", result.stderr)
        self.assertNotIn("fixture-key", result.stdout + result.stderr)

    def test_direct_privacy(self):
        for mode, marker in (("0", "Ran 17 tests"), ("7", "Traceback"),
                             ("offline", "Connection refused"), ("residue", "cleanup denied")):
            with self.subTest(mode=mode):
                result, _, _ = self.execute("private-" + mode, direct=True)
                self.assertIn(marker, result.stderr)
                if mode.isdigit():
                    self.assertEqual(result.returncode, int(mode))
                    self.assertIn("destination 遠端測試機", result.stdout)
                else:
                    self.assertNotEqual(result.returncode, 0)
                for value in ("fixtureacct", "node.invalid", REMOTE["tmp_dir"]):
                    self.assertNotIn(value, result.stdout + result.stderr)

    def test_privacy_keeps_count(self):
        for account in ("test", "tests"):
            for code, state in ((0, "success"), (7, "failure")):
                with self.subTest(account=account, code=code):
                    result, rows, _ = self.execute(f"private-{code}", account)
                    self.assertEqual(result.returncode, code)
                    self.assertEqual(rows[0]["state"], state)
                    self.assertIn(f"(exit {code}) tests=17", rows[0]["description"])
                    self.assertNotIn("node.invalid", result.stdout + result.stderr)

    def test_direct_untracked_secret(self):
        result, _, _ = self.execute("untracked", direct=True)
        if result.returncode:
            self.assertRegex(result.stdout + result.stderr, "未追蹤|未納入|untracked|工作樹不乾淨")
        else:
            self.assertIn("owner-present False False", result.stdout)

    def test_archive_owner_privacy(self):
        result, _, _ = self.execute("archive", direct=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("owner-present False False", result.stdout)

    def test_remote_result(self):
        for code, state in ((0, "success"), (7, "failure")):
            with self.subTest(code=code):
                result, rows, head = self.execute(str(code))
                self.assertEqual(result.returncode, code, result.stderr)
                self.assertEqual(rows[0]["state"], state)
                self.assertIn(f"(exit {code}) tests=17", rows[0]["description"])
                self.assertIn("remote-output", result.stdout)
                self.assertIn("Ran 17 tests", result.stderr)
                self.assertIn(head, result.stdout)
                self.assertRegex(result.stdout.replace("remote-output", ""), "runner|remote|遠端")

    def test_default_min_below_eight(self):
        result, _, _ = self.execute("loaded", direct=True, max_parallel=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("workers 4\n", result.stdout)
        self.assertRegex(result.stdout, r"parallel=4\b")

    def test_loaded_parallel(self):
        for mode, options, expected in (("loaded", {}, 8),
                                        ("loaded", {"min_parallel": 5}, 5),
                                        ("loaded-small", {"min_parallel": 5}, 2)):
            with self.subTest(mode=mode, expected=expected):
                result, rows, _ = self.execute(mode, **options)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(rows[0]["state"], "success")
                self.assertIn(f"workers {expected}\n", result.stdout)
                self.assertRegex(result.stdout, rf"parallel={expected}\b")

    def test_environment_exit(self):
        failure, rows, _ = self.execute("1")
        self.assertEqual(rows[0]["state"], "failure")
        self.assertEqual(failure.returncode, 1)
        for mode in ("offline", "busy", "missing", "cleanup"):
            with self.subTest(mode=mode):
                result, rows, _ = self.execute(mode)
                self.assertEqual(rows[0]["state"], "error")
                self.assertNotIn(result.returncode, (0, failure.returncode))

    def test_running_environment_exit(self):
        for mode in ("residue", "dropped", "killed"):
            with self.subTest(mode=mode):
                result, rows, _ = self.execute(mode)
                self.assertIn("remote-output", result.stdout)
                self.assertEqual(rows[0]["state"], "error")
                self.assertNotIn(result.returncode, (0, 1))

    def test_invalid_target_stops(self):
        for direct in (False, True):
            for target in ("ssh://@node.invalid", "fixture@"):
                with self.subTest(direct=direct, target=target):
                    result, rows, _ = self.execute("invalid-target", direct=direct, ssh_target=target)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn("ssh_target", result.stderr)
                    self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))

    def test_remote_unavailable(self):
        for mode, reason in (("offline", "refused|連線|unreachable"),
                             ("busy", "資源|記憶體|resource|memory|capacity"),
                             ("missing", "mount|工具|tool")):
            with self.subTest(mode=mode):
                result, rows, _ = self.execute(mode)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(rows[0]["state"], "error")
                self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))
                self.assertRegex(result.stderr.lower(), reason)

    def test_no_cat(self):
        result, rows, _ = self.execute("no-cat")
        self.assertNotIn("remote-output", result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cat", result.stderr)
        self.assertEqual(rows[0]["state"], "error")
        self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))

    def test_missing_run_tools(self):
        for tool in ("mkdir", "rmdir", "sleep", "id"):
            with self.subTest(tool=tool):
                result, rows, _ = self.execute("no-" + tool)
                self.assertNotEqual(result.returncode, 0)
                self.assertRegex(result.stderr, rf"\b{tool}\b")
                self.assertEqual(rows[0]["state"], "error")
                self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))

    def test_missing_load_tool(self):
        result, rows, _ = self.execute("no-cut")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"\bcut\b")
        self.assertEqual(rows[0]["state"], "error")
        self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))

    def test_core_tools(self):
        for tool in ("getconf", "nproc"):
            with self.subTest(missing=tool):
                result, rows, _ = self.execute("without-" + tool)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(rows[0]["state"], "success")
        known, _, _ = self.execute("no-cut")
        result, rows, _ = self.execute("no-getconf,nproc")
        self.assertEqual(rows[0]["state"], "error")
        self.assertEqual(result.returncode, known.returncode, result.stderr)
        self.assertRegex(result.stderr, r"\b(getconf|nproc)\b")

    def test_cleanup_timeout_privacy(self):
        from unittest.mock import patch
        import remote_suite

        root = Path(_paths.tmpdir())
        config = root / "config.toml"
        config.write_text("[remote_test]\n" + "".join(
            f"{k} = {json.dumps(v)}\n" for k, v in REMOTE.items()))
        metrics = "cpu_cores=8\nload_1m=0\nmem_total_kb=8000000\nmem_available_kb=6000000\nprobe_ok=1"

        def ssh(cmd, **kwargs):
            self.assertEqual(cmd[0], "ssh")
            if "-G" in cmd:
                return subprocess.CompletedProcess(cmd, 0, "hostname runner\n", "")
            if "python3 -I -c" in cmd[-1]:
                raise subprocess.TimeoutExpired(cmd, kwargs["timeout"])
            return subprocess.CompletedProcess(cmd, 0, metrics if cmd[-1] == "sh -s" else "", "")

        with patch.object(subprocess, "run", ssh), self.assertRaises(remote_suite.RemoteTestError) as error:
            remote_suite.main(["--config", str(config), "--worktree", str(root), "--", "true"])
        self.assertIn("清除", str(error.exception))
        self.assertNotIn("python3 -I -c", str(error.exception))

    def test_cleanup_error(self):
        result, rows, _ = self.execute("cleanup")
        self.assertNotIn("remote-output", result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cleanup denied", result.stderr)
        self.assertEqual(rows[0]["state"], "error")
        self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))

    def test_blocked_upload(self):
        result, rows, _ = self.execute("blocked")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(rows[0]["state"], "error")

    def test_remote_empty(self):
        result, rows, _ = self.execute("empty")
        self.assertIn("remote-output", result.stdout)
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn("success", [row["state"] for row in rows])
        self.assertNotEqual(rows[0]["state"], "pending")

    def test_ssh_sigkill(self):
        result, rows, _ = self.execute("killed")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(rows[0]["state"], "error", result.returncode)
        self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))
        self.assertRegex(result.stderr.lower(), "連線|中斷|connection|disconnect")

    def test_remote_disconnect(self):
        result, rows, _ = self.execute("dropped")
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(rows[0]["state"], "error")
        self.assertFalse(any(row["state"] in ("success", "failure") for row in rows))
        self.assertRegex(result.stderr.lower(), "closed|連線|中斷")


class RemotePreflight(unittest.TestCase):
    @staticmethod
    def remote_path(missing):
        tools = Path(_paths.tmpdir()) / "bin"
        tools.mkdir()
        absent = set(missing.split(","))
        for name in {"mount", "unshare"} - absent:
            (tools / name).write_text("#!/bin/sh\nexit 0\n")
            (tools / name).chmod(0o755)
        for tool in [*Path("/usr/bin").iterdir(), *Path("/bin").iterdir()]:
            if tool.name not in absent and not os.path.lexists(tools / tool.name):
                (tools / tool.name).symlink_to(tool)
        return str(tools)

    def collect(self, extra, missing=""):
        local = fixtures.fake_run()

        def run(cmd, *args, **kwargs):
            if cmd[0] != "ssh":
                return local(cmd, *args, **kwargs)
            if "-G" in cmd:
                result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
                return result.returncode, result.stdout, result.stderr
            if "runner" not in cmd:
                return 255, "", "Connection refused: node.invalid FIXTUREACCT fixtureacct /tmp/suites"
            command = " ".join(cmd[cmd.index("runner") + 1:])
            stdin = next((arg for arg in args if isinstance(arg, str)), kwargs.get("input") or "")
            result = subprocess.run(["/bin/sh", "-c", command], input=stdin, capture_output=True, text=True, timeout=20,
                                    env=dict(PATH=self.remote_path(missing), HOME=_paths.tmpdir()))
            return result.returncode, result.stdout.strip(), result.stderr.strip()

        return preflight.collect(dict(fixtures.CFG, **extra), run=run, scan_root=_paths.tmpdir(),
                                 settings_files=fixtures.SETTINGS, which=lambda cli: "/bin/" + cli)

    def failures(self, config, missing=""):
        rows = self.collect({"remote_test": dict(config)}, missing)
        return "\n".join(" ".join(map(str, row[1:])) for row in rows if not row[0])

    def test_remote_settings(self):
        for key in REMOTE:
            with self.subTest(missing=key):
                invalid = REMOTE.copy()
                del invalid[key]
                self.assertIn(key, self.failures(invalid))
        for key in ("max_parallel", "tmpfs_mb", "memory_mb"):
            for value in (0, -1, True, "bad"):
                with self.subTest(key=key, value=value):
                    self.assertIn(key, self.failures(dict(REMOTE, **{key: value})))

    def check_target(self, target, missing_ssh=False):
        local = fixtures.fake_run()
        probes = []
        parses = []
        strict = ["ssh", "-F", "/dev/null", "-G", "--", target]

        def run(cmd, *args, **kwargs):
            if cmd[0] != "ssh":
                return local(cmd, *args, **kwargs)
            if "-G" in cmd:
                parses.append(cmd)
                if missing_ssh:
                    raise FileNotFoundError("ssh")
                if cmd != strict:
                    self.assertEqual([arg for arg in cmd if arg != "--"], ["ssh", "-G", target])
                    return 255, "", "Bad configuration option"
                result = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=5)
                return result.returncode, result.stdout, result.stderr
            probes.append(cmd)
            return 0, "", ""

        cfg = dict(fixtures.CFG, remote_test=dict(REMOTE, ssh_target=target))
        rows = preflight.collect(cfg, run=run, scan_root=_paths.tmpdir(),
                                 settings_files=fixtures.SETTINGS, which=lambda cli: "/bin/" + cli)
        self.assertIn(strict, parses)
        errors = "\n".join(" ".join(map(str, row[1:])) for row in rows if not row[0])
        return errors, probes

    def test_missing_ssh_parser(self):
        errors, probes = self.check_target("node.invalid", missing_ssh=True)
        self.assertIn("找不到 ssh", errors)
        self.assertNotIn("無法解析", errors)
        self.assertFalse(probes)

    def test_local_ssh_targets(self):
        for target in ("ssh://@node.invalid", "ssh://fixture@[::1]:9", "@fixture-host",
                       "ssh://fixture@node.invalid:99999", "fixture@"):
            with self.subTest(target=target):
                errors, probes = self.check_target(target)
                self.assertIn("ssh_target", errors)
                self.assertFalse(probes)
        for target in ("fixture@node.invalid", "ssh://fixture@node.invalid:22", "node.invalid"):
            with self.subTest(target=target):
                errors, probes = self.check_target(target)
                self.assertFalse(errors)
                self.assertTrue(probes)

    def test_reject_unparseable_target(self):
        errors = self.failures(dict(REMOTE, ssh_target="ssh://fixture@[::1]:9"))
        self.assertIn("ssh_target", errors)
        self.assertNotIn("Connection refused", errors)

    def test_reject_root_tmp_dir(self):
        self.assertIn("tmp_dir", self.failures(dict(REMOTE, tmp_dir="/")))

    def test_reject_root_aliases(self):
        for value in ("//", "/.", "/./"):
            with self.subTest(value=value):
                self.assertIn("tmp_dir", self.failures(dict(REMOTE, tmp_dir=value)))

    def test_min_parallel_limit(self):
        config = dict(REMOTE, tmp_dir=_paths.tmpdir(), min_parallel=17)
        self.assertIn("min_parallel", self.failures(config))

    def test_preflight_privacy(self):
        config = dict(REMOTE, tmp_dir=_paths.tmpdir())
        rows = self.collect({"remote_test": config})
        details = "\n".join(str(row) for row in rows if "遠端測試機" in row[1])
        self.assertTrue(details)
        self.assertNotIn(config["ssh_target"], details)
        self.assertNotIn(config["tmp_dir"], details)

    def test_preflight_error_privacy(self):
        for target in ("fixtureacct@NODE.INVALID", "ssh://fixtureacct@node.invalid:2222"):
            with self.subTest(target=target):
                errors = self.failures(dict(REMOTE, ssh_target=target))
                self.assertIn("Connection refused", errors)
                self.assertNotRegex(errors.lower(), r"node\.invalid|fixtureacct|/tmp/suites")

    def test_remote_ready(self):
        baseline = self.collect({})
        rows = self.collect({"remote_test": dict(REMOTE, tmp_dir=_paths.tmpdir())})
        self.assertEqual([row for row in rows if not row[0]], [row for row in baseline if not row[0]])
        self.assertGreater(len(rows), len(baseline))

    def test_remote_tools(self):
        self.assertIn("mount", self.failures(dict(REMOTE, tmp_dir=_paths.tmpdir()), missing="mount"))

    def test_no_cat(self):
        self.assertIn("cat", self.failures(dict(REMOTE, tmp_dir=_paths.tmpdir()), missing="cat"))

    def test_missing_run_tools(self):
        for tool in ("mkdir", "rmdir", "sleep", "id"):
            with self.subTest(tool=tool):
                errors = self.failures(dict(REMOTE, tmp_dir=_paths.tmpdir()), missing=tool)
                self.assertRegex(errors, rf"\b{tool}\b")

    def test_missing_probe_tools(self):
        for tool in ("awk", "cut"):
            with self.subTest(tool=tool):
                errors = self.failures(dict(REMOTE, tmp_dir=_paths.tmpdir()), missing=tool)
                self.assertRegex(errors, rf"\b{tool}\b")

    def test_core_tools(self):
        config = dict(REMOTE, tmp_dir=_paths.tmpdir())
        for tool in ("getconf", "nproc"):
            with self.subTest(missing=tool):
                self.assertNotRegex(self.failures(config, missing=tool), "getconf|nproc")
        self.assertRegex(self.failures(config, missing="getconf,nproc"), r"\b(getconf|nproc)\b")

    def test_remote_namespace(self):
        self.assertIn("unshare", self.failures(dict(REMOTE, tmp_dir=_paths.tmpdir()), missing="unshare"))
