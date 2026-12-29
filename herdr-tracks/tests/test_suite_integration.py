import json
import os
from pathlib import Path
import shlex
import subprocess
import unittest

import _paths
import test_lead_run as tlr
import lead_run


HEAD = "a" * 40
GH = """#!/usr/bin/env python3
import json
import os
from pathlib import Path
import sys

args = sys.argv[1:]
head = "a" * 40
log = Path(__file__).with_name("statuses.json")
fixture = log.with_name("account.json")
login = "tst"
if fixture.exists():
    head, login = json.loads(fixture.read_text())
    if args == ["auth", "token", "--user", "fin-acct"]:
        if not login:
            sys.exit(1)
        print("fixture-final")
        sys.exit(0)
    if os.environ.get("GH_TOKEN") != "fixture-final":
        sys.exit("unexpected credential")
rows = json.loads(log.read_text())
if args[:3] == ["pr", "view", "12"]:
    print(json.dumps(dict(url="https://github.com/o/r/pull/12", state="OPEN", headRefOid=head)))
elif args[:2] == ["api", "graphql"]:
    from _snapshot_gh import snapshot_reply
    print(snapshot_reply(args, dict(commits=[dict(oid=head)])))
elif args[:2] == ["api", "repos/o/r/commits/" + head]:
    print(json.dumps({"commit": {"message": "docs(x): 說明（#7）"}, "files": []}))
elif args[:3] == ["pr", "diff", "12"]:
    pass
elif args[:2] == ["api", "user"]:
    print(login)
elif "repos/o/r/statuses/" + head in args and "POST" in args:
    fields = dict(arg.split("=", 1) for arg in args if "=" in arg)
    rows.insert(0, dict(fields, creator={"login": login}))
    log.write_text(json.dumps(rows))
elif any(arg.split("?")[0] == "repos/o/r/commits/" + head + "/statuses" for arg in args):
    print(json.dumps([rows] if "--slurp" in args else rows))
else:
    sys.exit(str(args))
"""


class SuiteIntegrationTest(unittest.TestCase):
    def setUp(self):
        root = Path(_paths.tmpdir())
        (root / "_snapshot_gh.py").write_bytes(Path(__file__).with_name("_snapshot_gh.py").read_bytes())
        self.log = root / "statuses.json"
        self.log.write_text("[]")
        for name, source in (("gh", GH), ("git", """#!/bin/sh
case "$*" in
    "rev-parse HEAD") echo aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa ;;
    "ls-files -z") printf 'tests/test_subset.py\\0' ;;
    "rev-parse --show-prefix"|status*) exit 0 ;;
    *) exit 1 ;;
esac
""")):
            tool = root / name
            tool.write_text(source)
            tool.chmod(0o755)
        config = root / "config.toml"
        config.write_text('[forge]\nfull_suite_command = "python3 -I -m unittest discover -s checks"\n')
        self.env = dict(os.environ, GH_TOKEN="fixture", HERDR_TRACKS_CONFIG=str(config),
                        PATH=str(root) + os.pathsep + os.environ["PATH"])
        io = tlr.FakeIO()
        io.gh = lambda *args: subprocess.check_output(["gh", *args], env=self.env, text=True)
        io.pr_snapshot = lambda pr: lead_run.fetch_snapshot(io, "o/r", pr)
        self.runner, _, _ = tlr.make(str(root), config=str(config), io=io)
        self.runner.ctx.update(pr=12, head=HEAD, round=1)
        self.repo = Path(self.runner.wt_path)
        (self.repo / "tests").mkdir(parents=True)
        (self.repo / "checks").mkdir()
        (self.repo / "tests/test_subset.py").write_text(
            "import unittest\nclass Subset(unittest.TestCase):\n    def test_ok(self): self.assertTrue(True)\n")
        task = self.runner.review_task("tester", 12)
        self.command = shlex.split(next(line for line in task.splitlines()
                                        if "full_suite.py" in line and "--pr" in line))

    def guard(self):
        return self.runner.merge_guard(7, {"pr": 12, "head_sha": HEAD})

    def test_configured_failure_blocks_merge_despite_passing_subset(self):
        (self.repo / "checks/test_required.py").write_text(
            "import unittest\nclass Required(unittest.TestCase):\n    def test_required(self): self.fail('required')\n")
        self.assertIn("full-suite", self.guard())
        result = subprocess.run(self.command, env=self.env, capture_output=True, text=True)
        rows = json.loads(self.log.read_text())
        with self.subTest("status"):
            self.assertNotIn("success", [row["state"] for row in rows])
        with self.subTest("exit"):
            self.assertNotEqual(result.returncode, 0, result.stdout)
        with self.subTest("failure"):
            self.assertEqual(rows[0]["state"], "failure", result.stderr)
            self.assertEqual(rows[0]["context"], "full-suite")
            self.assertIn("(exit 1) tests=1", rows[0]["description"])
        with self.subTest("merge"):
            self.assertIsNotNone(self.guard())

    def test_only_verifier_success_for_configured_suite_allows_merge(self):
        (self.repo / "checks/test_required.py").write_text(
            "import unittest\nclass Required(unittest.TestCase):\n"
            "    def test_one(self): self.assertTrue(True)\n"
            "    def test_two(self): self.assertTrue(True)\n")
        result = subprocess.run(self.command, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = json.loads(self.log.read_text())
        self.assertEqual(rows[0]["state"], "success")
        self.assertIsNone(self.guard())
        rows[0]["creator"]["login"] = "bld"
        self.log.write_text(json.dumps(rows))
        self.assertIn("full-suite", self.guard())
        self.assertIn("(exit 0) tests=2", rows[0]["description"])
