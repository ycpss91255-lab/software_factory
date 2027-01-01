import json
import multiprocessing
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths
import lead
from test_final_gate_queue import Forge, execute
from test_merge_conflict_queue import status


HEAD = "a" * 40
SUITE = Path(__file__).resolve().parents[1] / "use/full_suite.py"
GH = """#!/usr/bin/env python3
import json, os, sys
from pathlib import Path

args = sys.argv[1:]
changed = Path("advanced").exists()
mode, head, repo, queue = json.loads(Path("fixture").read_text())
if args[:2] == ["pr", "view"]:
    print(json.dumps(dict(url="https://github.com/" + repo + "/pull/" + args[2],
                          state="CLOSED" if changed and mode == "closed" else "OPEN",
                          headRefOid="d"*40 if changed and mode == "head" else head,
                          baseRefName="release" if changed and mode == "retarget" else "agent")))
elif args[:2] == ["api", "user"]:
    print("fin-acct")
elif args[:2] == ["api", "graphql"]:
    if mode == "unavailable":
        sys.exit(1)
    target = {*repo.split("/"), "agent"}
    found = target <= {a.partition("=")[2] for a in args}
    print(queue if found else json.dumps({"data": {"repository": {"mergeQueue": None}}}))
elif any(a.endswith(("/branches/agent", "/branches/release")) for a in args):
    if mode == ("unreadable-after" if changed else "unreadable-before"):
        sys.exit(1)
    print(("c" if changed else "b") * 40)
elif "POST" in args and any(a.endswith("/statuses/" + head) for a in args):
    fields = dict(a.split("=", 1) for a in args if "=" in a)
    with open("published", "a") as log:
        print(json.dumps(fields), file=log)
elif any("/statuses" in a for a in args):
    print("[[]]")
else:
    sys.exit(str(args))
"""
GIT = """#!/bin/sh
case "$*" in
    "rev-parse HEAD") echo "$TIP" ;;
    "rev-parse --show-prefix") exit 0 ;;
    status*) if test -f advanced && test "$MODE" = dirty; then echo " M tracked"; fi ;;
    *) exit 1 ;;
esac
"""


def suite(root, mode="pass", setting="true", repo="o/r", pr=12, head=HEAD):
    (root / "fixture").write_text(json.dumps([mode, head, repo, status(queue=mode != "absent", sha=head)[1]]))
    for name, source in (("gh", GH), ("git", GIT.replace("$TIP", head).replace("$MODE", mode))):
        tool = root / name
        tool.write_text(source)
        tool.chmod(0o755)
    config = root.parent / "config.toml"
    config.write_text('[forge]\nfull_suite_command = "python3 -I -m unittest discover"\n[merge]\n'
                      + (f"queue_runs_tests = {setting}\n" if setting else ""))
    (root / "test_case.py").write_text(
        "import os, unittest\nfrom pathlib import Path\n"
        "class Check(unittest.TestCase):\n"
        "    def test_result(self):\n"
        "        if " + repr(mode == "concurrent") + ":\n"
        "            import time\n"
        "            Path('started').touch()\n"
        "            deadline = time.monotonic() + 15\n"
        "            while not Path('advanced').exists():\n"
        "                self.assertLess(time.monotonic(), deadline)\n"
        "                time.sleep(0.02)\n"
        "        else:\n"
        "            Path('advanced').touch()\n"
        f"        self.assertNotEqual({mode!r}, 'fail')\n")
    env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"], GH_TOKEN="fixture")
    proc = subprocess.run([sys.executable, "-I", SUITE, "--pr", str(pr), "--head", head,
                           "--config", config, "--worktree", root], env=env, text=True, capture_output=True)
    if not (root / "published").exists():
        raise AssertionError(proc.stderr)
    rows = [json.loads(line) for line in (root / "published").read_text().splitlines()]
    return proc, rows


def queue_worker(ws, n, pipe):
    class Queued(Forge):
        queued = False
        confirmed = False
        rows = None

        def reply(self, cmd, env=None):
            op = cmd[1:3]
            if op == ["pr", "merge"]:
                self.queued = True
                pipe.send("enqueue")
                return 0, ""
            if op == ["api", "graphql"] and not any("pageInfo" in a for a in cmd):
                self.confirmed = self.queued
                return status(state="MERGED" if self.merged else "OPEN", sha=self.head,
                              entry="QUEUED" if self.queued and not self.merged else None)
            if op == ["pr", "view"] and self.confirmed and not self.merged:
                pipe.send("queued")
                pipe.recv()
                self.merged = True
                if n == 7:
                    Path(ws, "suite", "advanced").touch()
            if self.rows and any("/statuses" in a for a in cmd):
                return 0, json.dumps([self.rows])
            return super().reply(cmd, env)

    forge = Queued(n, n + 5, 0)

    def run(issue, io, **kwargs):
        io.queue_runs_tests = True
        return lead.run_issue(issue, io, **kwargs)

    def verify(argv):
        head = argv[argv.index("--head") + 1]
        proc, rows = suite(Path(ws, "suite"), "concurrent", repo=forge.repo, pr=forge.pr, head=head)
        forge.rows = [dict(row, sha=head, creator=dict(login="fin-acct")) for row in reversed(rows)]
        forge.behind = 1
        pipe.send(rows[-1]["state"])
        return proc.returncode, proc.stdout + proc.stderr

    def observe(event):
        if event in ("builder", "final"):
            pipe.send(event)

    code, result = execute(ws, forge, observe, run_issue=run, run_suite=verify if n == 8 else None)
    pipe.send((code, result))


class BaseAdvanceTest(unittest.TestCase):
    def test_second_pr_reaches_final_and_queue_after_first_merges(self):
        import time

        ws = _paths.tmpdir()
        root = Path(ws, "suite")
        root.mkdir()
        ctx = multiprocessing.get_context("spawn")

        def start(n):
            parent, child = ctx.Pipe()
            proc = ctx.Process(target=queue_worker, args=(ws, n, child))
            proc.start()
            child.close()
            self.addCleanup(parent.close)
            self.addCleanup(proc.join, 5)
            self.addCleanup(proc.kill)
            return parent

        def receive(pipe):
            self.assertTrue(pipe.poll(15))
            return pipe.recv()

        first = start(7)
        self.assertEqual(receive(first), "final")
        self.assertEqual(receive(first), "enqueue")
        self.assertEqual(receive(first), "queued")
        second = start(8)
        deadline = time.monotonic() + 15
        while not (root / "started").exists():
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.02)
        first.send(True)
        self.assertEqual(receive(first)[0], 0)
        state = receive(second)
        self.assertEqual((state, receive(second)), ("success", "final"))
        self.assertEqual(receive(second), "enqueue")
        self.assertEqual(receive(second), "queued")
        second.send(True)
        self.assertEqual(receive(second)[0], 0)

    def test_publish_actual_result_only_with_confirmed_testing_queue(self):
        for mode, setting, expected in [
            ("pass", "true", "success"), ("fail", "true", "failure"),
            ("closed", "true", "error"), ("head", "true", "error"), ("dirty", "true", "error"),
            ("absent", "true", "error"), ("unavailable", "true", "error"),
            ("pass", "false", "error"), ("pass", None, "error"), ("pass", '"true"', "error"),
            ("pass", "1", "error"), ("retarget", "true", "error"),
            ("unreadable-before", "true", "error"), ("unreadable-after", "true", "error"),
        ]:
            with self.subTest(mode=mode, setting=setting):
                root = Path(_paths.tmpdir()) / "suite"
                root.mkdir()
                proc, rows = suite(root, mode, setting)
                self.assertTrue((root / "advanced").exists(), proc.stderr)
                self.assertEqual([(r["context"], r["state"]) for r in rows],
                                 [("full-suite", "pending"), ("full-suite", expected)], proc.stderr)
                if expected == "error":
                    self.assertNotEqual(proc.returncode, 0)
                    self.assertEqual(rows[-1]["description"], "test --all (exit 1) tests=0")
                else:
                    expected_code = {"success": 0, "failure": 1}[expected]
                    self.assertEqual(proc.returncode, expected_code, proc.stderr)
                    self.assertEqual(rows[-1]["description"], f"test --all (exit {expected_code}) tests=1")
