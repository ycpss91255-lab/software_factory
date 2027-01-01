import contextlib
import json
import os
from pathlib import Path
import shutil
import signal
import unittest
from unittest.mock import patch

import _paths
import lead_run
import remote_suite
import test_shared_review_data as shared


SSH = """#!/usr/bin/env python3
import os
from pathlib import Path
import sys

root = Path(__file__).parent
if "-G" in sys.argv:
    print("user demo", "hostname demo.invalid", sep="\\n")
elif (root / "offline").exists():
    (root / "offline").unlink()
    print("Connection refused", file=sys.stderr)
    sys.exit(255)
elif sys.argv[-1] == "sh -s":
    sys.stdin.read()
    print("cpu_cores=8", "load_1m=0", "mem_total_kb=33554432",
          "mem_available_kb=30000000", "docker=1", "probe_ok=1", sep="\\n")
else:
    os.execl("/bin/sh", "sh", "-c", sys.argv[-1])
"""

UNSHARE = """#!/bin/sh
set -eu
shift 9
export HERDR_REMOTE_PARALLEL="$4"
shift 7
echo "$HERDR_REMOTE_PARALLEL" >> "$(dirname "$0")/uploads"
cd "$(mktemp -d "$(dirname "$0")/repo.XXXXXX")"
tar -xf - <&3
echo 1 >&5
exec 5>&-
exec "$@"
"""


INTERRUPT = """import contextlib, os, signal, time, unittest
from pathlib import Path
trace, stopped, box = Path({trace!r}), Path({stopped!r}), Path({box!r})
class Example(unittest.TestCase):
    def test_case(self):
        with trace.open("a") as log:
            print({name!r}, file=log)
        print("ran", {name!r})
        rank = trace.read_text().splitlines().index({name!r})
        deadline = time.monotonic() + 10
        while rank > 1 and not stopped.exists():
            self.assertLess(time.monotonic(), deadline)
            text = ""
            for path in box.rglob("*"):
                with contextlib.suppress(OSError):
                    text += path.read_text(errors="replace") if path.is_file() else ""
            if rank == 2 and sum(f"ran {{n}}" in text for n in {names!r}) > 1:
                time.sleep(0.5)
                stopped.touch()
                os.kill({lead}, signal.SIGINT)
            time.sleep(0.05)
"""


PARALLEL = """import time, unittest
from pathlib import Path
trace = Path({trace!r})
class Example(unittest.TestCase):
    def test_case(self):
        with trace.open("a") as log:
            print("+1", file=log)
        deadline = time.monotonic() + 3
        while trace.read_text().count("+1") < 2 and time.monotonic() < deadline:
            time.sleep(0.05)
        time.sleep(0.5)
        with trace.open("a") as log:
            print("-1", file=log)
"""


UNAVAILABLE = """#!/bin/sh
case " $* " in
    *" -G "*) printf 'user demo\\nhostname demo.invalid\\n' ;;
    *) echo unavailable >&2; exit {code} ;;
esac
"""


class RelatedRemoteTest(unittest.TestCase):
    def setUp(self):
        self.review = shared.SharedReviewTest()
        self.review.setUp()
        self.names = [f"tests/test_case_{i}.py" for i in range(4)]
        self.runner = self.review.s.r

    def remote(self, fail=None):
        root = Path(self.review.s.tmp)
        self.base = root / "runs"
        self.uploads = root / "uploads"
        git = f"""#!/bin/sh
if [ "$3" = ls-files ]; then
    cd "$2" && find tests -type f -print0
else
    exec "{shutil.which('git')}" "$@"
fi
"""
        for name, script in (("ssh", SSH), ("unshare", UNSHARE), ("git", git)):
            tool = root / name
            tool.write_text(script)
            tool.chmod(0o755)
        env = patch.dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)
        self.review.related_files(self.names, configured=False)
        Path(self.runner.config).write_text(
            f'[remote_test]\nssh_target="demo.invalid"\ntmp_dir={json.dumps(str(self.base))}\n'
            'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
        wt = Path(self.runner.wt_path)
        for name in self.names + ["tests/test_unrelated.py"]:
            (wt / name).write_text(
                "import os, unittest\n"
                "class Example(unittest.TestCase):\n"
                "    def test_case(self):\n"
                f"        print('ran {name}', os.environ['HERDR_REMOTE_PARALLEL'])\n"
                f"        self.assertTrue({name in self.names and name != fail})\n")

    def test_remote_batch_records_selected_files_and_cleans_up(self):
        self.remote()
        rcfg = remote_suite.load_config(self.runner.config)
        remote_suite.run_remote(self.runner.wt_path, ["python3", "-V"], rcfg)
        self.assertEqual(self.uploads.read_text().splitlines(), ["2"])
        self.uploads.unlink()
        result = self.review.verify_with_restarts()
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.uploads.read_text().splitlines(), ["2"])
        self.assertFalse(self.base.exists() and any(self.base.iterdir()))
        packet = json.loads(self.review.packet().read_text())
        checks = [c for c in packet["checks"] if c["kind"] == "related"]
        self.assertCountEqual([c["command"][-1] for c in checks], [Path(n).name for n in self.names])
        for check in checks:
            self.assertEqual(check["exit_code"], 0)
            self.assertIn(f"ran tests/{check['command'][-1]} 2", check["output"])
            self.assertEqual(check["output"].count("ran tests/"), 1)

    def test_remote_failure_returns_original_feedback(self):
        self.remote(fail=self.names[1])
        result = self.review.verify_with_restarts()
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn("related 失敗 (exit 1)", result["feedback"])
        self.assertIn("test_case_1", result["feedback"])
        self.assertIn("AssertionError", result["feedback"])
        self.assertEqual(self.review.tasks(), [])
        self.assertNotIn("related", self.review.events)
        self.assertFalse(self.base.exists() and any(self.base.iterdir()))

    def test_remote_recovers_after_connection_refused_without_local_fallback(self):
        self.remote()
        offline = Path(self.review.s.tmp) / "offline"
        offline.touch()
        result = self.review.verify_with_restarts()
        self.assertFalse(offline.exists(), "未嘗試遠端連線")
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(self.uploads.read_text().splitlines(), ["2"])
        self.assertEqual(self.review.events.count("replay"), 1)

    def saved(self):
        box = Path(self.review.s.box)
        text = "".join(p.read_text(errors="replace") for p in box.rglob("*") if p.is_file())
        return [name for name in self.names if f"ran {name}" in text]

    def test_remote_restart_skips_saved_batch_only_on_same_head(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.setUp()
                self.remote()
                review = self.review
                trace = Path(review.s.tmp) / "executed"
                stopped = Path(review.s.tmp) / "stopped"
                for name in self.names:
                    (Path(self.runner.wt_path) / name).write_text(INTERRUPT.format(
                        name=name, trace=str(trace), stopped=str(stopped), box=review.s.box,
                        names=self.names, lead=os.getpid()))
                config = self.runner.config
                previous = signal.signal(signal.SIGINT, signal.default_int_handler)
                try:
                    with contextlib.suppress(KeyboardInterrupt, lead_run.Waiting):
                        self.runner.verify(7)
                finally:
                    signal.signal(signal.SIGINT, previous)
                self.assertTrue(stopped.exists(), "遠端執行期間沒有先存下已完成的測試檔")
                self.assertEqual(review.tasks(), [])
                self.assertFalse(self.base.exists() and any(self.base.iterdir()))
                saved = self.saved()
                trace.write_text("")
                review.restart()
                review.s.r.config = config
                if changed:
                    review.head = "d" * 40
                    snap = review.s.io.snap
                    snap.update(head_sha=review.head, body=snap["body"].replace(shared.G, review.head),
                                commits=[shared.red(), shared.green("bld", sha=review.head)])
                result = review.verify_with_restarts()
                self.assertEqual(result.get("review"), "pass", result)
                expected = [n for n in self.names if changed or n not in saved]
                self.assertCountEqual(trace.read_text().splitlines(), expected)
                self.assertNotIn("related", review.events)
                packet = json.loads(review.packet().read_text())
                self.assertEqual(packet["head"], review.head)
                self.assertCountEqual([c["command"][-1] for c in packet["checks"] if c["kind"] == "related"],
                                      [Path(n).name for n in self.names])

    def test_interrupted_local_review_reuses_only_same_head(self):
        for changed in (False, True):
            with self.subTest(changed=changed):
                self.setUp()
                review = self.review
                calls = review.related_files(self.names)
                config = self.runner.config
                shell = self.runner.sh

                def interrupt(argv, **kwargs):
                    if argv[-1] == self.names[2] and len(calls) == 2:
                        calls.append(argv)
                        raise KeyboardInterrupt
                    return shell(argv, **kwargs)

                self.runner.sh = interrupt
                with self.assertRaises(KeyboardInterrupt):
                    self.runner.verify(7)
                self.assertEqual([a[-1] for a in calls], self.names[:3])
                review.restart()
                review.s.r.config = config
                if changed:
                    review.head = "d" * 40
                    snap = review.s.io.snap
                    snap.update(head_sha=review.head, body=snap["body"].replace(shared.G, review.head),
                                commits=[shared.red(), shared.green("bld", sha=review.head)])
                result = review.verify_with_restarts()
                self.assertEqual(result.get("review"), "pass", result)
                expected = self.names if changed else self.names[2:]
                self.assertEqual([a[-1] for a in calls[3:]], expected)
                packet = json.loads(review.packet().read_text())
                self.assertEqual(packet["head"], review.head)
                self.assertEqual([c["command"][-1] for c in packet["checks"] if c["kind"] == "related"],
                                 self.names)

    def test_local_progress_is_saved_before_next_batch(self):
        self.review.related_files(self.names)
        shell = self.runner.sh
        seen = []

        def run(argv, **kwargs):
            result = shell(argv, **kwargs)
            if argv[0] != "remote-test":
                return result
            if argv[-1] == self.names[2]:
                seen.extend(self.saved())
            return 0, f"ran {argv[-1]}"

        self.runner.sh = run
        result = self.review.verify_with_restarts()
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(seen, self.names[:2])

    def test_remote_runs_uploaded_copy_with_either_runner(self):
        for runner in ([], ["python3", "-m", "unittest"]):
            with self.subTest(runner=runner):
                self.setUp()
                self.remote()
                if runner:
                    with Path(self.runner.config).open("a") as config:
                        config.write(f"[test]\ncommand={json.dumps(runner)}\n")
                for name in self.names:
                    (Path(self.runner.wt_path) / name).write_text(
                        "import os, unittest\nclass Example(unittest.TestCase):\n"
                        "    def test_case(self):\n        print('source', os.path.realpath(__file__))\n")
                result = self.review.verify_with_restarts()
                self.assertNotIn("related", self.review.events)
                self.assertEqual(result.get("review"), "pass", result)
                packet = json.loads(self.review.packet().read_text())
                checks = [c for c in packet["checks"] if c["kind"] == "related"]
                self.assertCountEqual([Path(c["command"][-1]).name for c in checks],
                                      [Path(n).name for n in self.names])
                for check in checks:
                    self.assertRegex(check["output"], rf"source \S+/{Path(check['command'][-1]).name}")
                    self.assertNotIn(os.path.realpath(self.runner.wt_path), check["output"])

    def test_remote_runs_configured_number_of_files_at_once(self):
        self.remote()
        trace = Path(self.review.s.tmp) / "running"
        for name in self.names:
            (Path(self.runner.wt_path) / name).write_text(PARALLEL.format(trace=str(trace)))
        result = self.review.verify_with_restarts()
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "pass", result)
        running, most = 0, 0
        for line in trace.read_text().split():
            running += int(line)
            most = max(most, running)
        self.assertEqual(most, 2)

    def test_remote_keeps_zero_case_and_unavailable_records(self):
        self.names = ["tests/helper.py", *self.names[:2]]
        self.remote()
        (Path(self.runner.wt_path) / self.names[1]).write_text("import unittest\n")
        result = self.review.verify_with_restarts()
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "pass", result)
        checks = json.loads(self.review.packet().read_text())["checks"]
        related = {c["command"][-1]: c for c in checks if c["kind"] == "related"}
        self.assertEqual({n: c["exit_code"] for n, c in related.items()}, {"test_case_0.py": 5, "test_case_1.py": 0})
        self.assertEqual(related["test_case_0.py"].get("status"), "沒有執行案例")
        self.assertNotIn("status", related["test_case_1.py"])
        self.assertEqual([c["path"] for c in checks if c["kind"] == "unavailable"], ["tests/helper.py"])

    def test_remote_failures_return_first_file_in_order(self):
        self.remote()
        for name, delay in ((self.names[1], 1), (self.names[3], 0)):
            (Path(self.runner.wt_path) / name).write_text(
                "import time, unittest\nclass Example(unittest.TestCase):\n    def test_case(self):\n"
                f"        time.sleep({delay})\n        self.fail('broken {name}')\n")
        result = self.review.verify_with_restarts()
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn("related 失敗 (exit 1)", result["feedback"])
        self.assertIn(f"broken {self.names[1]}", result["feedback"])
        self.assertNotIn(f"broken {self.names[3]}", result["feedback"])

    def test_remote_failure_packet_keeps_all_file_results(self):
        self.remote(fail=self.names[1])
        (Path(self.runner.wt_path) / self.names[3]).write_text(
            "import unittest\nclass Example(unittest.TestCase):\n"
            "    def test_case(self):\n"
            f"        print('ran {self.names[3]}')\n"
            "        self.fail()\n")
        result = self.review.verify_with_restarts()
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn("related 失敗 (exit 1)", result["feedback"])
        self.assertIn(f"ran {self.names[1]}", result["feedback"])
        self.assertNotIn(Path(self.names[3]).stem, result["feedback"])
        path, = Path(self.review.s.box).rglob(f"i*-pr*-r*-{self.review.head}.json")
        packet = json.loads(path.read_text())
        related = [c for c in packet["checks"] if c["kind"] == "related"]
        self.assertEqual([c["exit_code"] for c in related], [0, 1, 0, 1])
        for check, name in zip(related, self.names):
            self.assertEqual(check["command"][-1], Path(name).name)
            self.assertIn(f"ran {name}", check["output"])
            self.assertEqual(check["output"].count("ran tests/"), 1)

    def test_remote_results_after_failure_keep_order_and_zero_case_label(self):
        self.remote(fail=self.names[1])
        finished = Path(self.review.s.tmp) / "finished"
        wt = Path(self.runner.wt_path)
        (wt / self.names[2]).write_text(
            "import time, unittest\nfrom pathlib import Path\n"
            "deadline = time.monotonic() + 10\n"
            f"while not Path({str(finished)!r}).exists():\n"
            "    assert time.monotonic() < deadline\n    time.sleep(0.05)\n"
            "time.sleep(0.5)\n")
        (wt / self.names[3]).write_text(
            "import unittest\nfrom pathlib import Path\nclass Example(unittest.TestCase):\n"
            f"    def test_case(self):\n        Path({str(finished)!r}).touch()\n")
        result = self.review.verify_with_restarts()
        self.assertNotIn("related", self.review.events)
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn(f"ran {self.names[1]}", result["feedback"])
        path, = Path(self.review.s.box).rglob(f"i*-pr*-r*-{self.review.head}.json")
        related = [c for c in json.loads(path.read_text())["checks"] if c["kind"] == "related"]
        self.assertEqual([(c["command"][-1], c["exit_code"], c.get("status")) for c in related],
                         [("test_case_0.py", 0, None), ("test_case_1.py", 1, None),
                          ("test_case_2.py", 5, "沒有執行案例"), ("test_case_3.py", 0, None)])

    def test_remote_unavailable_escalates_without_builder_return(self):
        for code, waits in ((255, True), (127, False)):
            with self.subTest(code=code):
                self.setUp()
                self.remote()
                (Path(self.review.s.tmp) / "ssh").write_text(UNAVAILABLE.format(code=code))
                config = self.runner.config
                now, waited, result = 100.0, 0, None
                while result is None and waited < 5:
                    self.review.s.r.clock = lambda: now
                    try:
                        with patch("time.sleep"):
                            result = self.review.s.r.verify(7)
                    except lead_run.Waiting as waiting:
                        if waiting.reason != "running":
                            result = dict(blocker=waiting.detail)
                            break
                        waited += 1
                        now += lead_run.ROUND_POLL_S
                        self.review.restart()
                        self.review.s.r.config = config
                self.assertNotIn("related", self.review.events)
                self.assertTrue(result and result.get("blocker"), result)
                self.assertIsNone(result.get("review"), result)
                self.assertEqual(bool(waited), waits)
                self.assertEqual(self.review.tasks(), [])
