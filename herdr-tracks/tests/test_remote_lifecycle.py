import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import unittest
from concurrent.futures import ThreadPoolExecutor

import _paths
import test_remote_suite as fixtures


NAMESPACE = ["unshare", "-rm", "--pid", "--fork", "--kill-child", "--mount-proc"]

SSH = r"""#!/usr/bin/env python3
import fcntl
import os
from pathlib import Path
import resource
import select
import subprocess
import sys
import threading
import time

root = Path(__file__).parent
cmd = sys.argv[-1]
if "-G" in sys.argv:
    print("hostname", cmd)
    sys.exit(0)
if cmd == "sh -s":
    sys.stdin.read()
    state = root / "load"
    load, memory = state.read_text().split() if state.exists() else (0, 6000000)
    print(f"cpu_cores=8\nload_1m={load}\nmem_total_kb=8000000\nmem_available_kb={memory}\nprobe_ok=1")
    sys.exit(0)
if "suite.py" not in cmd:
    if (root / "no-proc").exists() and "ht-remote-" in cmd:
        os.execlp("unshare", "unshare", "-rm", "sh", "-c",
                  'mount -t tmpfs tmpfs /proc && touch "$1" && exec sh -c "$2"',
                  "_", str(root / "proc-hidden"), cmd)
    os.execlp("sh", "sh", "-c", cmd)

ready = root / "ready"
if (root / "detached").exists():
    proc = subprocess.Popen(["sh", "-c", cmd], stdin=subprocess.PIPE,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    while not ready.exists() or not ready.read_text():
        if select.select([0], [], [], 0.02)[0]:
            proc.stdin.write(os.read(0, 65536))
            proc.stdin.flush()
    if os.fork():
        print("Connection closed", file=sys.stderr, flush=True)
        os._exit(255)
    os.setsid()
    os.closerange(0, 3)
    time.sleep(60)
    os._exit(0)
drop = (root / "drop").exists()
if (root / "any-owner").exists():
    os.environ["TAR_OPTIONS"] = "--no-same-owner"
if (root / "denied").exists():
    Path("/proc/sys/user/max_user_namespaces").write_text("0")
if (root / "capped").exists():
    resource.setrlimit(resource.RLIMIT_AS, (400 << 20, 400 << 20))
proc = subprocess.Popen(["sh", "-c", cmd], stdin=subprocess.PIPE if drop else None)
if drop:
    def forward():
        while data := os.read(0, 65536):
            proc.stdin.write(data)
            proc.stdin.flush()

    threading.Thread(target=forward, daemon=True).start()
    while not ready.exists() and proc.poll() is None:
        time.sleep(0.02)
    proc.stdin.close()
rc = proc.wait()
if ready.exists():
    with ready.open() as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            (root / "alive").touch()
sys.exit(rc)
"""


class RemoteLifecycle(unittest.TestCase):
    def setUp(self):
        if not shutil.which("unshare"):
            self.skipTest("缺少 unshare")
        probe = subprocess.run([*NAMESPACE, *NAMESPACE, "true"], capture_output=True, text=True)
        if probe.returncode:
            self.skipTest("不支援巢狀 unshare：" + probe.stderr)
        self.root = Path(_paths.tmpdir()).resolve()
        self.base = self.root / "runs"

    def execute(self, body, limit=None, drop=False, identity=(), started=True):
        root = self.root
        repo = root / "repo"
        repo.mkdir()
        env = {**os.environ, "HOME": str(root), "PATH": str(root) + os.pathsep + os.environ["PATH"]}
        for key in list(env):
            if key.startswith("GIT_"):
                del env[key]

        def git(*args):
            return subprocess.check_output(["git", *args], cwd=repo, env=env, text=True).strip()

        git("init", "-q")
        git("config", "user.name", "fixture")
        git("config", "user.email", "fixture@example.invalid")
        (repo / "suite.py").write_text(
            "import fcntl, os, time\n"
            f"ready = open({str(root / 'ready')!r}, 'w')\n"
            "fcntl.flock(ready, fcntl.LOCK_EX)\n"
            "print('tests=1', flush=True)\n" + body)
        git("add", "suite.py")
        git("commit", "-qm", "fixture")
        head = git("rev-parse", "HEAD")
        for name, source in (("gh", fixtures.suite.GH), ("ssh", SSH)):
            tool = root / name
            tool.write_text(source)
            tool.chmod(0o755)
        (root / "statuses.json").write_text("[]")
        (root / "account.json").write_text(json.dumps([head, "fin-acct"]))
        if drop:
            (root / "drop").touch()
        config = root / "config.toml"
        settings = dict(fixtures.REMOTE, tmp_dir=str(self.base), max_parallel=4, min_parallel=1)
        config.write_text('[forge]\nfull_suite_command = "python3 -I suite.py"\n[remote_test]\n' +
                          "".join(f"{k} = {json.dumps(v)}\n" for k, v in settings.items()))
        use = Path(_paths.__file__).resolve().parents[1] / "use"
        if limit is not None:
            timer = root / "timeout"
            timer.write_text('#!/bin/sh\n[ "$3" -gt 0 ] && [ "$3" -le 1800 ] || exit 99\n'
                             f'shift 3\nexec /usr/bin/timeout -k 3 {limit} "$@"\n')
            timer.chmod(0o755)
        result = subprocess.run([*NAMESPACE, *identity, sys.executable, "-I", use / "full_suite.py",
                                 "--worktree", repo, "--config", config, "--head", head,
                                 "--pr", "12", "--account", "fin-acct"],
                                env=env, capture_output=True, text=True, timeout=25)
        if started is not None:
            self.assertEqual((root / "ready").exists(), started, result.stderr)
        return result

    def test_success(self):
        result = self.execute("pass")
        self.assertNotIn("RESIDUE_PIDS", result.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("tests=1", result.stdout)

    def test_eof(self):
        result = self.execute("time.sleep(5)\nready.write('finished')", drop=True)
        self.assertEqual((self.root / "ready").read_text(), "", "關閉輸入後仍跑到結尾")
        self.assertFalse((self.root / "alive").exists())
        self.assertNotEqual(result.returncode, 0)

    def test_timeout(self):
        result = self.execute("time.sleep(12)", limit=2)
        self.assertEqual(result.returncode, 124, result.stderr)
        self.assertFalse((self.root / "alive").exists())

    def test_exit_code(self):
        result = self.execute("raise SystemExit(7)")
        self.assertEqual(result.returncode, 7, result.stderr)

    def test_background(self):
        result = self.execute("if not os.fork():\n    os.closerange(0, 3)\n    time.sleep(12)")
        self.assertFalse((self.root / "alive").exists(), "背景程序仍持有鎖")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_tmp_parent(self):
        self.base = self.root / "missing" / "runs"
        result = self.execute("print('unexpected run')", started=None)
        self.assertFalse(self.base.parent.exists(), result.stderr)
        self.assertFalse((self.root / "ready").exists())
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, r"上層|上一層|父目錄|父資料夾|parent")

    def test_existing_directory(self):
        self.base.mkdir()
        self.execute("pass")
        self.assertEqual(list(self.base.iterdir()), [], "原有的暫存目錄應保留且沒有殘留")

    def test_directories(self):
        self.execute("pass")
        self.assertFalse(self.base.exists(), "本次建立的暫存目錄未移除")

    def test_directories_failure(self):
        for name, body, options in (("exit", "raise SystemExit(7)", {}),
                                    ("timeout", "time.sleep(12)", {"limit": 2}),
                                    ("eof", "time.sleep(5)", {"drop": True})):
            with self.subTest(name):
                self.root = Path(_paths.tmpdir()).resolve()
                self.base = self.root / "runs"
                self.execute(body, **options)
                self.assertFalse(self.base.exists(), "本次建立的暫存目錄未移除")

    def regular_user(self):
        identity = ["unshare", "-U", "--map-user=1234", "--map-group=1234"]
        probe = subprocess.run([*NAMESPACE, *identity, *NAMESPACE, "true"], capture_output=True, text=True)
        if probe.returncode:
            self.skipTest("不支援對應使用者的 unshare：" + probe.stderr)
        return identity

    def test_regular_user(self):
        result = self.execute("pass", identity=self.regular_user())
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_original_user(self):
        (self.root / "any-owner").touch()
        self.execute("ready.write(f'{os.getuid()} {os.getgid()}')", identity=self.regular_user())
        self.assertEqual((self.root / "ready").read_text(), "1234 1234")

    def test_memory_limit(self):
        (self.root / "capped").touch()
        result = self.execute("pass", started=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr.lower(), "ulimit|記憶體|memory")
        states = [row["state"] for row in json.loads((self.root / "statuses.json").read_text())]
        self.assertEqual(states[0], "error")
        self.assertFalse({"success", "failure"} & set(states))

    def test_namespace_denied(self):
        (self.root / "denied").touch()
        result = self.execute("pass", started=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr.lower(), "unshare|namespace|命名空間")
        states = [row["state"] for row in json.loads((self.root / "statuses.json").read_text())]
        self.assertEqual(states[0], "error")
        self.assertFalse({"success", "failure"} & set(states))

    def test_running_residue(self):
        (self.root / "detached").touch()
        result = self.execute("ready.write('running')\nready.flush()\ntime.sleep(60)")
        self.assertNotEqual(result.returncode, 0)
        self.assertRegex(result.stderr, "殘留|清除", "遠端仍在執行卻回報已清除")
        self.assertEqual(len(list(self.base.iterdir())), 1, "執行中的資料夾被移除")

    def test_remote_nice(self):
        self.execute("ready.write(str(os.nice(0)))")
        self.assertGreater(int((self.root / "ready").read_text()), os.nice(0))

    def test_parallel(self):
        for name, load, memory, allowed in (("cap", 0, 6000000, {4}), ("load", 6, 6000000, {1, 2}),
                                            ("memory", 0, 2600000, {1, 2})):
            with self.subTest(name):
                self.root = Path(_paths.tmpdir()).resolve()
                self.base = self.root / "runs"
                (self.root / "load").write_text(f"{load} {memory}")
                self.execute("ready.write(os.environ['HERDR_REMOTE_PARALLEL'])")
                self.assertIn(int((self.root / "ready").read_text()), allowed)

    def commit_suite(self, repo):
        for args in (("add", "suite.py"),
                     ("-c", "user.name=fixture", "-c", "user.email=fixture@example.invalid",
                      "-c", "commit.gpgsign=false", "commit", "-qm", "fixture")):
            subprocess.run(["git", *args], cwd=repo, check=True)

    def test_overlapping_runs_preserve_old_active_mount(self):
        repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", repo], check=True)
        ssh = self.root / "ssh"
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        config = self.root / "config.toml"
        settings = dict(fixtures.REMOTE, tmp_dir=str(self.base))
        config.write_text("[remote_test]\n" + "".join(
            f"{k} = {json.dumps(v)}\n" for k, v in settings.items()))
        ready = self.root / "started"
        release = self.root / "release"
        (repo / "suite.py").write_text(
            "from pathlib import Path\n"
            "import sys, time\n"
            "if sys.argv[1] == 'first':\n"
            "    data = Path.cwd() / 'data'\n"
            "    data.write_text('active')\n"
            "    Path(sys.argv[2]).touch()\n"
            "    while not Path(sys.argv[3]).exists():\n"
            "        time.sleep(0.02)\n"
            "    assert data.read_text() == 'active'\n"
            "else:\n"
            "    assert not (Path(sys.argv[2]) / sys.argv[3]).exists()\n")
        self.commit_suite(repo)

        def run(*args):
            cli = Path(_paths.__file__).resolve().parents[1] / "use" / "remote_suite.py"
            return subprocess.run(
                [sys.executable, "-I", cli, "--config", config, "--worktree", repo,
                 "--timeout", "30", "--", "python3", "-I", "suite.py", *args],
                env=dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]),
                capture_output=True, text=True, timeout=45)

        with ThreadPoolExecutor(1) as pool:
            first = pool.submit(run, "first", ready, release)
            try:
                deadline = time.monotonic() + 10
                while not ready.exists() and not first.done() and time.monotonic() < deadline:
                    time.sleep(0.02)
                if not ready.exists():
                    self.fail(first.result().stderr if first.done() else "第一次執行未就緒")
                active, = self.base.iterdir()
                stale = self.base / (active.name[:-1] + ("1" if active.name.endswith("0") else "0"))
                stale.mkdir()
                for path in (active, stale):
                    os.utime(path, (0, 0))
                second = run("second", self.base, stale.name)
                remaining = list(self.base.iterdir()) if self.base.exists() else []
            finally:
                release.touch()
            result = first.result()
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(remaining, [active])
        self.assertFalse(self.base.exists())

    def test_overlap_creator_finishes_first(self):
        repo = self.root / "repo"
        subprocess.run(["git", "init", "-q", repo], check=True)
        ssh = self.root / "ssh"
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        config = self.root / "config.toml"
        settings = dict(fixtures.REMOTE, tmp_dir=str(self.base))
        config.write_text("[remote_test]\n" + "".join(
            f"{k} = {json.dumps(v)}\n" for k, v in settings.items()))
        (repo / "suite.py").write_text(
            "from pathlib import Path\n"
            "import sys, time\n"
            "Path(sys.argv[1]).touch()\n"
            "while not Path(sys.argv[2]).exists():\n"
            "    time.sleep(0.02)\n")
        self.commit_suite(repo)
        cli = Path(_paths.__file__).resolve().parents[1] / "use" / "remote_suite.py"
        releases = [self.root / f"release-{name}" for name in ("first", "second")]

        def run(ready, release):
            return subprocess.run(
                [sys.executable, "-I", cli, "--config", config, "--worktree", repo,
                 "--timeout", "30", "--", "python3", "-I", "suite.py", ready, release],
                env=dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]),
                capture_output=True, text=True, timeout=45)

        with ThreadPoolExecutor(2) as pool:
            runs = []
            try:
                for release in releases:
                    ready = release.with_name(release.name + "-ready")
                    runs.append(pool.submit(run, ready, release))
                    deadline = time.monotonic() + 10
                    while not ready.exists() and not runs[-1].done() and time.monotonic() < deadline:
                        time.sleep(0.02)
                    self.assertTrue(ready.exists(), "執行未就緒")
                releases[0].touch()
                first = runs[0].result()
                remaining = list(self.base.iterdir())
            finally:
                for release in releases:
                    release.touch()
            second = runs[1].result()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertEqual(len(remaining), 1, "先結束的執行移除了仍在使用的資料夾")
        self.assertFalse(self.base.exists(), "兩次都結束後仍留下暫存目錄")

    def start(self, name, tmp_dir):
        repo = self.root / "repo"
        if not repo.exists():
            subprocess.run(["git", "init", "-q", repo], check=True)
            (repo / "suite.py").write_text(
                "from pathlib import Path\n"
                "import sys, time\n"
                "data = Path.cwd() / 'data'\n"
                "data.write_text('active')\n"
                "Path(sys.argv[1]).touch()\n"
                "while not Path(sys.argv[2]).exists():\n"
                "    time.sleep(0.02)\n"
                "assert data.read_text() == 'active'\n")
            self.commit_suite(repo)
            (self.root / "ssh").write_text(SSH)
            (self.root / "ssh").chmod(0o755)
        config, ready, release = (self.root / f"{name}-{part}" for part in ("config", "ready", "release"))
        config.write_text("[remote_test]\n" + "".join(
            f"{k} = {json.dumps(v)}\n" for k, v in dict(fixtures.REMOTE, tmp_dir=tmp_dir).items()))
        cli = Path(_paths.__file__).resolve().parents[1] / "use" / "remote_suite.py"
        proc = subprocess.Popen(
            [sys.executable, "-I", cli, "--config", config, "--worktree", repo,
             "--timeout", "30", "--", "python3", "-I", "suite.py", ready, release],
            env=dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]),
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)

        def finish():
            release.touch()
            return proc.communicate(timeout=45)[1]

        self.addCleanup(lambda: proc.returncode is None and finish())
        deadline = time.monotonic() + 10
        while not ready.exists() and proc.poll() is None and time.monotonic() < deadline:
            time.sleep(0.02)
        if not ready.exists():
            self.fail("執行未就緒：" + finish())
        return proc, finish

    def test_alias_keeps_active_mount(self):
        for kind in ("slash", "link"):
            with self.subTest(kind):
                self.root = Path(_paths.tmpdir()).resolve()
                self.base = self.root / "runs"
                first, finish_first = self.start("first", str(self.base))
                active, = self.base.iterdir()
                os.utime(active, (0, 0))
                link = self.root / "link"
                link.symlink_to(self.base)
                second, finish_second = self.start("second", f"{self.base}//" if kind == "slash" else str(link))
                kept = active.exists()
                errors = finish_second(), finish_first()
                self.assertTrue(kept, "同一目錄的另一種寫法使執行中的資料夾被刪除")
                self.assertEqual((second.returncode, first.returncode), (0, 0), errors)

    def test_alias_removes_created_base(self):
        first, finish_first = self.start("first", str(self.base))
        second, finish_second = self.start("second", f"{self.base}//")
        errors = finish_first(), finish_second()
        self.assertEqual((first.returncode, second.returncode), (0, 0), errors)
        self.assertFalse(self.base.exists(), "兩次都結束後仍留下暫存目錄")

    def test_unverifiable_directory_kept(self):
        self.execute(f"ready.write(os.listdir({str(self.base)!r})[0])")
        name = (self.root / "ready").read_text()
        stale = self.base / (name[:-1] + ("1" if name.endswith("0") else "0"))
        stale.mkdir(parents=True)
        os.utime(stale, (0, 0))
        self.root = Path(_paths.tmpdir()).resolve()
        (self.root / "no-proc").touch()
        self.execute("pass", started=None)
        self.assertTrue((self.root / "proc-hidden").exists(), "清除指令未在無程序資訊的環境執行")
        self.assertTrue(stale.exists(), "無法確認程序時仍刪除資料夾")

    def test_keep_manual_directory(self):
        manual = self.base / "ht-remote-manual"
        manual.mkdir(parents=True)
        os.utime(manual, (0, 0))
        self.execute("pass")
        self.assertTrue(manual.is_dir(), "誤刪 ht-remote-manual")

    def test_keep_near_miss_directories(self):
        names = {"ht-remote-" + suffix for suffix in (
            "0123456789a", "0123456789abc", "0123456789AB", "0123456789ag", "0123456789ab-old")}
        for name in names:
            path = self.base / name
            path.mkdir(parents=True)
            os.utime(path, (0, 0))
        self.execute("pass")
        kept = {path.name for path in self.base.iterdir()} if self.base.exists() else set()
        self.assertEqual(names - kept, set(), "誤刪不符合命名格式的資料夾")

    def test_stale_directories(self):
        self.execute(f"ready.write(os.listdir({str(self.base)!r})[0])")
        name = (self.root / "ready").read_text()
        stale, recent, filled = (self.base / (name[:-1] + end) for end in "abc")
        other = self.base / "other-tool"
        for path in (stale, recent, filled, other):
            path.mkdir(parents=True)
        (filled / "data").touch()
        for path in (stale, filled, other):
            os.utime(path, (0, 0))
        self.root = Path(_paths.tmpdir()).resolve()
        self.execute("pass")
        self.assertEqual(set(self.base.iterdir()), {recent, filled, other})
