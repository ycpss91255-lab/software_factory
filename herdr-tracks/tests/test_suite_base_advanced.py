import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths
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
                          baseRefName="agent")))
elif args[:2] == ["api", "user"]:
    print("fin-acct")
elif args[:2] == ["api", "graphql"]:
    if mode == "unavailable":
        sys.exit(1)
    print(queue)
elif any(a.endswith("/branches/agent") for a in args):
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
    config = Path(_paths.tmpdir()) / "config.toml"
    config.write_text('[forge]\nfull_suite_command = "python3 -I -m unittest discover"\n[merge]\n'
                      + (f"queue_runs_tests = {setting}\n" if setting else ""))
    (root / "test_case.py").write_text(
        "import os, unittest\nfrom pathlib import Path\n"
        "class Check(unittest.TestCase):\n"
        "    def test_result(self):\n"
        "        Path('advanced').touch()\n"
        f"        self.assertNotEqual({mode!r}, 'fail')\n")
    env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ["PATH"], GH_TOKEN="fixture")
    proc = subprocess.run([sys.executable, "-I", SUITE, "--pr", str(pr), "--head", head,
                           "--config", config, "--worktree", root], env=env, text=True, capture_output=True)
    if not (root / "published").exists():
        raise AssertionError(proc.stderr)
    rows = [json.loads(line) for line in (root / "published").read_text().splitlines()]
    return proc, rows


class BaseAdvanceTest(unittest.TestCase):
    def test_publish_actual_result_only_with_confirmed_testing_queue(self):
        for mode, setting, expected in [
            ("pass", "true", "success"), ("fail", "true", "failure"),
            ("closed", "true", "error"), ("head", "true", "error"), ("dirty", "true", "error"),
            ("absent", "true", "error"), ("unavailable", "true", "error"),
            ("pass", "false", "error"), ("pass", None, "error"), ("pass", '"true"', "error"),
        ]:
            with self.subTest(mode=mode, setting=setting):
                root = Path(_paths.tmpdir())
                proc, rows = suite(root, mode, setting)
                self.assertTrue((root / "advanced").exists(), proc.stderr)
                self.assertEqual([(r["context"], r["state"]) for r in rows],
                                 [("full-suite", "pending"), ("full-suite", expected)], proc.stderr)
                self.assertEqual(proc.returncode == 0, expected == "success")
                if expected != "error":
                    self.assertEqual(rows[-1]["description"], f"test --all (exit {proc.returncode}) tests=1")
