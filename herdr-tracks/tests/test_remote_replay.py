import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import unittest

from test_accept_replay import DISCOVER, ReplayRepo, red_message


SSH = r"""#!/usr/bin/env python3
import fcntl
import os
from pathlib import Path
import re
import select
import shlex
import signal
import socket
import subprocess
import sys
import tarfile
import tempfile
import threading
import time

root = Path(__file__).parent
if "-G" in sys.argv:
    print("hostname runner")
    sys.exit()
opts, flags, words = {}, set(), iter(sys.argv[1:-1])
for word in words:
    if re.fullmatch("-[MNTfnq]+", word):
        flags.update(word[1:])
    elif word[:2] == "-o":
        key, value = re.split("[= ]", word[2:] or next(words), maxsplit=1)
        opts.setdefault(key.lower(), value.strip())
    elif word[:2] in ("-S", "-O", "-i", "-F", "-p", "-l"):
        opts[word[1]] = word[2:] or next(words)
path = re.sub("%.", "x", opts.get("S") or opts.get("controlpath") or "none")
path = None if path == "none" else path
mode = "yes" if "M" in flags else opts.get("controlmaster", "no")
link = child = None
lost = threading.Event()


def dial():
    peer = socket.socket(socket.AF_UNIX)
    try:
        peer.connect(path)
        return peer
    except OSError:
        peer.close()


def occupy():
    if not (root / "capacity").exists():
        return None
    with (root / "connections").open("a") as log:
        print(os.getpid(), file=log)
    for i in range(int((root / "capacity").read_text())):
        slot = (root / f"slot{i}").open("a")
        try:
            fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
            time.sleep(0.1)
            return slot
        except BlockingIOError:
            slot.close()
    (root / "overload").touch()
    print("kex_exchange_identification: read: Connection reset by peer", file=sys.stderr)
    sys.exit(255)


def listen():
    with (root / "control").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if peer := dial():
            peer.close()
            return None
        Path(path).unlink(missing_ok=True)
        listener = socket.socket(socket.AF_UNIX)
        listener.bind(path)
        listener.listen(128)
        return listener


def serve(listener, idle):
    peers, quiet = [], time.monotonic()
    while root.exists():
        for item in select.select([listener, *peers], [], [], 0.05)[0]:
            if item is listener:
                peers.append(listener.accept()[0])
                continue
            word = item.recv(1)
            if word == b"q":
                Path(path).unlink(missing_ok=True)
                return
            if not word:
                peers.remove(item)
                item.close()
        if peers:
            quiet = time.monotonic()
        elif idle is not None and time.monotonic() - quiet > idle:
            Path(path).unlink(missing_ok=True)
            return


def idle_limit():
    persist = opts.get("controlpersist", "no").lower()
    if "N" in flags or persist in ("yes", "0"):
        return None
    if persist == "no":
        return 0.3
    return int(persist.rstrip("smh")) * {"m": 60, "h": 3600}.get(persist[-1], 1)


def watch():
    try:
        if link.recv(1):
            return
    except OSError:
        pass
    lost.set()
    if child:
        os.killpg(child.pid, signal.SIGKILL)


def drop():
    if link:
        link.sendall(b"q")
    sys.exit(255)


def execute(argv, cwd):
    global child
    child = subprocess.Popen(argv, cwd=cwd, start_new_session=True)
    if lost.is_set():
        os.killpg(child.pid, signal.SIGKILL)
    code = child.wait()
    return 255 if lost.is_set() else code


if "O" in opts:
    peer = dial() if path else None
    if peer and opts["O"] in ("exit", "stop"):
        peer.sendall(b"q")
    sys.exit(0 if peer else 255)
(root / "contact").touch()
if (root / "offline").exists():
    print("Connection refused", file=sys.stderr)
    sys.exit(255)
if path and mode != "yes":
    link = dial()
if not link:
    slot = occupy()
    listener = listen() if path and mode != "no" else None
    if listener:
        if "N" in flags and "f" not in flags:
            serve(listener, None)
            sys.exit()
        if os.fork() == 0:
            os.setsid()
            null = os.open(os.devnull, os.O_RDWR)
            for fd in range(3):
                os.dup2(null, fd)
            serve(listener, idle_limit())
            os._exit(0)
        listener.close()
        if slot:
            slot.close()
        if "N" in flags:
            sys.exit()
        link = dial()
if "N" in flags:
    sys.exit(255)
if link:
    threading.Thread(target=watch, daemon=True).start()
cmd = sys.argv[-1]
if cmd == "sh -s":
    sys.stdin.read()
    print("cpu_cores=8\nload_1m=0\nmem_total_kb=16000000\nmem_available_kb=12000000\ndocker=1\nprobe_ok=1")
elif "RESIDUE_DIR=" in cmd:
    run = Path(shlex.split(cmd)[-1])
    (root / "verified" / run.name).touch()
    sys.exit(int(run.exists()))
elif "unshare " in cmd and "tar " in cmd and "sh -c " in cmd:
    args = shlex.split(cmd)
    run = Path(args[5])
    assert run.parent == root / "remote"
    (root / "started" / run.name).touch()
    if (root / "residue").exists():
        run.mkdir()
    if (root / "disconnect").exists():
        sys.exit(255)
    if (root / "cut").exists() and len(list((root / "started").iterdir())) > 1:
        (root / "offline").touch()
        sys.exit(255)
    with tempfile.TemporaryDirectory(dir=run.parent) as cwd:
        with tarfile.open(fileobj=sys.stdin.buffer, mode="r|") as archive:
            archive.extractall(cwd, filter="data")
        os.environ["HERDR_REMOTE_PARALLEL"] = args[9]
        sys.exit(execute(args[12:], cwd))
"""


class RemoteReplay(unittest.TestCase):
    def setUp(self):
        self.r = ReplayRepo(self)
        self.root = Path(self.r.root)
        for folder in ("started", "verified", "remote"):
            (self.root / folder).mkdir()
        ssh = self.root / "ssh"
        ssh.write_text(SSH)
        ssh.chmod(0o755)
        self.trace = self.root / "events"
        self.trace.touch()
        self.config = self.root / "config.toml"
        Path(self.r.box, "lead-1.state.json").write_text(json.dumps({
            "replay": {"worktree": self.r.wt, "config": str(self.config)}
        }))

    def pair(self, n, name=None):
        test = f"test_case_{n}"
        source = f"""from pathlib import Path
import time
import unittest


class Case(unittest.TestCase):
    def {test}(self):
        value = Path('value').read_text() if Path('value').exists() else '0'
        with open({str(self.trace)!r}, 'a') as log:
            print('start', {n}, value, Path.cwd(), file=log, flush=True)
            if Path({str(self.root / 'delay')!r}).exists():
                time.sleep(0.6 if {n} == 1 else 0.2)
            if Path({str(self.root / 'gather')!r}).exists():
                deadline = time.monotonic() + 3
                while time.monotonic() < deadline and Path({str(self.trace)!r}).read_text().count('start ') < 3:
                    time.sleep(0.05)
                time.sleep(0.2)
            print('end', {n}, value, Path.cwd(), file=log)
        self.assertEqual(value, '{n}')
"""
        self.r.write("tests/test_calc.py", source, self.r.wt)
        red = self.r.commit(red_message(DISCOVER, f"FAIL: {name or test}"), self.r.wt)
        self.r.green(red, body=str(n), rel="value")
        return red[:12]

    def launch(self, limit=None, extra=""):
        config = '[init]\nlang = "en"\n'
        if limit:
            config += (f'[remote_test]\nssh_target = "runner"\ntmp_dir = "{self.root / "remote"}"\n'
                       f'max_parallel = {limit}\ntmpfs_mb = 512\nmemory_mb = 512\n{extra}\n')
        self.config.write_text(config)
        script = Path(__file__).resolve().parents[1] / "tools" / "accept.py"
        result = subprocess.run(
            [sys.executable, "-I", str(script), "--replay", "--worktree", self.r.wt,
             "--branch", "topic", "--base", "base", "--box", self.r.box, "--config", str(self.config)],
            env=dict(os.environ, PATH=str(self.root) + os.pathsep + os.environ["PATH"]),
            capture_output=True, text=True, timeout=45,
        )
        self.assertFalse(list(Path(self.r.box, "replay").glob("*")))
        return result.returncode, result.stdout + result.stderr

    def replay(self, limit=None, extra=""):
        code, report = self.launch(limit, extra)
        self.assertFalse(list((self.root / "remote").iterdir()))
        self.assertEqual(*({p.name for p in (self.root / folder).iterdir()}
                           for folder in ("started", "verified")))
        return code, report

    def test_session_checks_once(self):
        self.pair(1)
        self.pair(2)
        record = r"""
kind = ("probe" if cmd == "sh -s" else
        "tools" if 'command -v "$t"' in cmd else
        "cleanup" if cmd.startswith("python3 -I -c ") and "RESIDUE_DIR=" not in cmd else None)
if kind:
    with (root / "checks").open("a") as log:
        print(kind, file=log)
"""
        (self.root / "ssh").write_text(SSH.replace('if cmd == "sh -s":', record + 'if cmd == "sh -s":'))
        code, report = self.replay(2)
        self.assertEqual(code, 0, report)
        self.assertCountEqual((self.root / "checks").read_text().splitlines(), ["tools", "probe", "cleanup"])

    def test_session_four_connections(self):
        reds = [self.pair(n) for n in range(1, 41)]
        (self.root / "capacity").write_text("4")
        (self.root / "ssh").write_text(SSH.replace("cpu_cores=8", "cpu_cores=64").replace("000000", "0000000"))
        code, report = self.replay(64)
        self.assertFalse((self.root / "overload").exists(), report)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)
        self.assertLess(len((self.root / "connections").read_text().splitlines()), len(reds))

    def test_session_retry_interrupted_pair(self):
        reds = [self.pair(1), self.pair(2)]
        cut = r"""
    if len(list((root / "started").iterdir())) == 3 and not (root / "dropped").exists():
        (root / "dropped").touch()
        sys.exit(255)
"""
        marker = '    if (root / "disconnect").exists():'
        (self.root / "ssh").write_text(SSH.replace(marker, cut + marker))
        code, report = self.replay(1)
        self.assertTrue((self.root / "dropped").exists())
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)
        starts = [line.split()[1:3] for line in self.trace.read_text().splitlines() if line.startswith("start ")]
        self.assertEqual(starts, [["1", "0"], ["1", "1"], ["2", "1"], ["2", "2"]])
        self.assertEqual(len(list((self.root / "verified").iterdir())), 5)

    def watch_git(self, *names):
        git = self.root / "git"
        git.write_text(f"""#!/usr/bin/env python3
import os
from pathlib import Path
import sys
import time

name = next((arg for arg in sys.argv if arg in {names!r}), None)
if name:
    with Path(__file__).with_name("snapshots").open("a") as events:
        print(1, name, file=events, flush=True)
        time.sleep(0.4)
        print(-1, name, file=events)
os.execv({shutil.which("git")!r}, sys.argv)
""")
        git.chmod(0o755)

    def snapshot_peak(self):
        running = peak = 0
        for event in (self.root / "snapshots").read_text().splitlines():
            running += int(event.split()[0])
            peak = max(peak, running)
        return peak

    def test_session_snapshot_limit(self):
        for n in range(1, 9):
            self.pair(n)
        self.watch_git("checkout")
        code, report = self.replay(8)
        self.assertEqual(code, 0, report)
        self.assertLessEqual(self.snapshot_peak(), 4)

    def test_session_connection_setting(self):
        reds = [self.pair(n) for n in range(1, 7)]
        (self.root / "capacity").write_text("2")
        code, report = self.replay(6, "max_connections = 2")
        self.assertFalse((self.root / "overload").exists(), report)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)

    def test_session_key_path_privacy(self):
        self.pair(1)
        for stage, marker, indent in (("connect", '(root / "contact").touch()', ""),
                                      ("run", '    if (root / "disconnect").exists():', "    ")):
            with self.subTest(stage=stage):
                fault = (f"{indent}print(f'Load key \"{{opts[\"i\"]}}\": Permission denied', file=sys.stderr)\n"
                         f"{indent}sys.exit(255)\n")
                (self.root / "ssh").write_text(SSH.replace(marker, fault + marker))
                code, report = self.replay(1, 'ssh_key = "./keys/id"')
                self.assertGreater(code, 2, report)
                self.assertIn("Permission denied", report)
                self.assertNotIn("keys/id", report)
                self.assertNotIn(os.getcwd(), report)
                self.assertIn('Load key "本機金鑰"', report)

    def test_session_runs_exceed_connections(self):
        reds = [self.pair(n) for n in range(1, 9)]
        (self.root / "capacity").write_text("4")
        gather = r"""
    deadline = time.monotonic() + 15
    while len(list((root / "started").iterdir())) < 8 and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
"""
        marker = '    if (root / "disconnect").exists():'
        (self.root / "ssh").write_text(SSH.replace(marker, gather + marker))
        (self.root / "delay").touch()
        code, report = self.replay(8)
        self.assertFalse((self.root / "overload").exists(), report)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)
        running = peak = 0
        for line in self.trace.read_text().splitlines():
            running += 1 if line.startswith("start ") else -1
            peak = max(peak, running)
        self.assertGreater(peak, 4)

    def test_session_lowers_parallel_after_cut(self):
        for n in range(1, 7):
            self.pair(n, "test_other" if n == 4 else None)
        crowd = r"""
    for i in range(3):
        place = (root / f"place{i}").open("a")
        try:
            fcntl.flock(place, fcntl.LOCK_EX | fcntl.LOCK_NB)
            break
        except BlockingIOError:
            place.close()
    else:
        with (root / "crowded").open("a") as log:
            print(run.name, file=log)
        sys.exit(255)
    deadline = time.monotonic() + 10
    while not (root / "crowded").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
    time.sleep(0.5)
"""
        marker = '    if (root / "disconnect").exists():'
        (self.root / "ssh").write_text(SSH.replace(marker, crowd + marker))
        code, report = self.replay(4)
        self.assertEqual(code, 1, report)
        self.assertEqual(re.findall(r"紅 \w+ 綠 \w+：(不?通過)", report),
                         ["通過", "通過", "通過", "不通過", "通過", "通過"], report)
        self.assertEqual(len((self.root / "crowded").read_text().splitlines()), 1)

    def test_session_recovers_shared_connection(self):
        reds = [self.pair(n) for n in range(1, 9)]
        (self.root / "capacity").write_text("4")
        cut = r"""
    if len(list((root / "started").iterdir())) == 8 and not (root / "dropped").exists():
        (root / "dropped").touch()
        drop()
    deadline = time.monotonic() + 15
    while not (root / "dropped").exists() and time.monotonic() < deadline:
        time.sleep(0.05)
"""
        marker = '    if (root / "disconnect").exists():'
        (self.root / "ssh").write_text(SSH.replace(marker, cut + marker))
        code, report = self.replay(8)
        self.assertFalse((self.root / "overload").exists(), report)
        self.assertTrue((self.root / "dropped").exists(), report)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)

    def test_session_rechecks_cleanup_after_cut(self):
        reds = [self.pair(1), self.pair(2)]
        cut = r"""
if "RESIDUE_DIR=" in cmd and len(list((root / "started").iterdir())) == 3 and not (root / "dropped").exists():
    (root / "dropped").touch()
    sys.exit(255)
"""
        marker = 'if cmd == "sh -s":'
        (self.root / "ssh").write_text(SSH.replace(marker, cut + marker))
        code, report = self.replay(1)
        self.assertTrue((self.root / "dropped").exists(), report)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)
        starts = [line.split()[1:3] for line in self.trace.read_text().splitlines() if line.startswith("start ")]
        self.assertEqual(starts[:2], [["1", "0"], ["1", "1"]])
        self.assertNotIn("1", [n for n, _ in starts[2:]])

    def test_session_pack_limit(self):
        for n in range(1, 9):
            self.pair(n)
        self.watch_git("checkout", "ls-files")
        code, report = self.replay(8)
        self.assertEqual(code, 0, report)
        self.assertIn("ls-files", (self.root / "snapshots").read_text())
        self.assertLessEqual(self.snapshot_peak(), 4)

    def test_session_prepare_setting(self):
        for n in range(1, 7):
            self.pair(n)
        self.watch_git("checkout", "ls-files")
        code, report = self.replay(6, "max_prepare = 2")
        self.assertEqual(code, 0, report)
        self.assertLessEqual(self.snapshot_peak(), 2)

    def test_remote_matches_local_verdict_and_failure_names(self):
        self.pair(1)
        self.pair(2, "test_other")
        code, local = self.replay()
        self.assertEqual(code, 1, local)
        self.assertFalse((self.root / "contact").exists())
        self.assertEqual(self.trace.read_text().count("start "), 4)
        self.trace.write_text("")
        remote_code, remote = self.replay(2)
        self.assertEqual(remote_code, code, remote)
        pattern = r"紅 \w+ 綠 \w+：不?通過|FAIL: \w+"
        expected = re.findall(pattern, local)
        self.assertEqual(len(expected), 4, local)
        self.assertEqual(re.findall(pattern, remote), expected, remote)
        runs = [line.split(maxsplit=3) for line in self.trace.read_text().splitlines() if line.startswith("start")]
        self.assertCountEqual([(n, value) for _, n, value, _ in runs],
                              [("1", "0"), ("1", "1"), ("2", "1"), ("2", "2")])
        for _, _, _, cwd in runs:
            self.assertIn(self.root / "remote", Path(cwd).parents)

    def test_parallel_pairs_preserve_order_and_limit(self):
        reds = [self.pair(n) for n in range(1, 4)]
        (self.root / "delay").touch()
        code, report = self.replay(2)
        self.assertEqual(code, 0, report)
        self.assertEqual(re.findall(r"紅 (\w+) 綠", report), reds, report)
        active = set()
        peak = 0
        for line in self.trace.read_text().splitlines():
            event, group, value, cwd = line.split(maxsplit=3)
            if event == "start":
                self.assertNotIn(group, active)
                active.add(group)
                peak = max(peak, len(active))
            else:
                active.remove(group)
        self.assertFalse(active)
        self.assertEqual(peak, 2)

    def test_connection_fault_is_retryable_without_local_fallback(self):
        self.pair(1)
        for mode in ("offline", "disconnect"):
            with self.subTest(mode=mode):
                flag = self.root / mode
                flag.touch()
                self.trace.write_text("")
                code, report = self.replay(1)
                flag.unlink()
                self.assertGreater(code, 2, report)
                self.assertLess(code, 126, report)
                self.assertRegex(report, r"環境|連線|重試|遠端")
                self.assertNotRegex(report, r"紅綠重跑不?通過|紅 \w+ 綠 \w+：不?通過")
                self.assertEqual(self.trace.read_text(), "")
                self.assertTrue((self.root / "contact").exists())
                self.assertEqual(any((self.root / "started").iterdir()), mode == "disconnect")

    def test_remote_residue_prevents_success(self):
        self.pair(1)
        (self.root / "residue").touch()
        code, report = self.launch(1)
        self.assertNotEqual(code, 0, report)
        self.assertNotIn("紅綠重跑通過", report)
        self.assertTrue(list((self.root / "verified").iterdir()), report)

    def test_lost_link_during_replay_is_retryable_without_verdict(self):
        self.pair(1)
        (self.root / "cut").touch()
        code, report = self.launch(1)
        self.assertGreater(code, 2, report)
        self.assertLess(code, 126, report)
        self.assertNotRegex(report, r"紅綠重跑不?通過|紅 \w+ 綠 \w+：不?通過")
        self.assertTrue((self.root / "offline").exists(), report)
        for line in self.trace.read_text().splitlines():
            self.assertIn(self.root / "remote", Path(line.split(maxsplit=3)[3]).parents)

    def test_parallel_runs_follow_configured_limit(self):
        for n in range(1, 4):
            self.pair(n)
        (self.root / "gather").touch()
        for limit in (1, 3):
            with self.subTest(limit=limit):
                self.trace.write_text("")
                code, report = self.replay(limit)
                self.assertEqual(code, 0, report)
                running = peak = 0
                for line in self.trace.read_text().splitlines():
                    running += 1 if line.startswith("start ") else -1
                    peak = max(peak, running)
                self.assertEqual(peak, limit)

    def test_remote_keeps_diff_premise_and_retraction_rules(self):
        def source(name, want):
            return f"""from pathlib import Path
import sys
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import {name}


class Case(unittest.TestCase):
    def test_{name}(self):
        with open({str(self.trace)!r}, 'a') as log:
            print({name!r}, Path.cwd(), file=log)
        self.assertEqual({name}.value(), {want})
"""

        def red(name, folder="", hunk=""):
            self.r.write(f"{folder}tests/test_{name}.py", source(name, 1), self.r.wt)
            command = DISCOVER.replace("test_calc", f"test_{name}")
            message = red_message(f"cd {folder} && {command}" if folder else command, f"FAIL: test_{name}")
            if hunk:
                path = f"{folder}{name}.py"
                message += f"\n```diff\n--- a/{path}\n+++ b/{path}\n@@ -2 +2 @@\n-    return 1\n+{hunk}\n```\n"
            return self.r.commit(message, self.r.wt)

        def premise(name, text):
            self.r.write(f"tests/test_{name}.py", text, self.r.wt)
            return self.r.commit("test(calc): premise — 調整案例（#1）\n\n原因：修正前提。", self.r.wt)

        for path, value in (("pkg/patched", 1), ("harmless", 1), ("adopted", 0), ("withdrawn", 0)):
            self.r.write(f"{path}.py", f"def value():\n    return {value}\n", self.r.wt)
        self.r.commit("chore: 準備既有程式（#1）", self.r.wt)
        self.r.green(red("patched", "pkg/", "    return 0"), rel="patched.txt")
        self.r.green(red("harmless", hunk="    return 0 + 1"), rel="harmless.txt")
        self.r.green(red("adopted"), rel="adopted.py", body="def value():\n    return 2\n")
        revised = premise("adopted", source("adopted", 2))
        withdrawn = red("withdrawn")
        retracted = premise("withdrawn", "import unittest\n")
        self.r.green(withdrawn, rel="withdrawn.txt")
        for limit in (None, 2):
            with self.subTest(limit=limit):
                self.trace.write_text("")
                code, report = self.replay(limit)
                self.assertEqual(code, 1, report)
                self.assertEqual(re.findall(r"紅 \w+ 綠 \w+(（附diff）)?：(不?通過|已由 premise 撤回)", report), [
                    ("（附diff）", "通過"), ("（附diff）", "不通過"), ("", "通過"), ("", "已由 premise 撤回"),
                ], report)
                self.assertEqual(re.findall(r"FAIL: \w+", report), ["FAIL: test_patched", "FAIL: test_adopted"])
                self.assertIn(f"綠燈採用的提交：{revised}", report)
                self.assertIn(f"已由 premise 撤回（{retracted}）", report)
                runs = [line.split(maxsplit=1) for line in self.trace.read_text().splitlines()]
                self.assertEqual({name for name, _ in runs}, {"patched", "harmless", "adopted"})
                for _, cwd in runs:
                    self.assertEqual(self.root / "remote" in Path(cwd).parents, limit is not None)
