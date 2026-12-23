import io
import json
import os
from pathlib import Path
from contextlib import redirect_stderr, redirect_stdout
import sys
import unittest
from unittest.mock import patch

import _paths
import coordinator
from test_coordinator_stuck import FakeGit, FakeHerdr, WORK


GH = r'''
import json, os, re, sys
from pathlib import Path
from urllib.parse import unquote

root = Path(os.environ["WATCH_TEST"])
args = sys.argv[1:]
if args[:2] == ["auth", "token"]:
    print("fixture")
    sys.exit()
if args[:2] == ["api", "user"]:
    print("lead")
    sys.exit()
cmd = unquote(" ".join(args))
with (root / "calls").open("a") as log:
    print(cmd, file=log)
data = json.loads((root / "remote").read_text())
if data.get("error"):
    sys.exit(data["error"])
issues = data["issues"]
match = re.search(r"issues/(\d+)|issue view (\d+)", cmd)
headers = "-i" in args or "--include" in args
if match:
    issue = issues[next(x for x in match.groups() if x)]
    comments = issue.pop("history")
    if "/comments" in cmd:
        since = re.search(r"since=([^& ]+)", cmd)
        result = [c for c in comments if not since or c["updated_at"] > since[1]]
    elif args[0] == "issue":
        result = dict(issue, state=issue["state"].upper(), comments=comments)
    else:
        result = issue
else:
    tag = data.get("etag")
    if tag and re.search(r"if-none-match:\s*" + re.escape(tag), cmd, re.I):
        print("HTTP/2.0 304 Not Modified\n")
        sys.exit()
    result = data.get("page", list(issues.values()))
    for item in result:
        item.pop("history", None)
    if headers:
        print("HTTP/2.0 200 OK")
        if tag:
            print("ETag:", tag)
        if data.get("link"):
            print("Link:", data["link"])
        print()
if match and headers:
    print("HTTP/2.0 200 OK\n")
print(json.dumps(result))
'''

OLD = "2026-01-01T00:00:00Z"
NEW = "2026-01-02T00:00:00Z"


class ConditionalWatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        gh = self.root / "gh"
        gh.write_text(f"#!{sys.executable}\n" + GH)
        gh.chmod(0o755)
        env = patch.dict(os.environ, WATCH_TEST=str(self.root), PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)
        cfg = self.root / "repo.toml"
        cfg.write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n')
        self.state = str(self.root / "state.json")
        self.argv = ["watch", "--all", "--stuck", "--state", self.state, "--ws", str(self.root)]
        self.log = self.root / "calls"
        self.table = coordinator.StatusTable()
        self.herdr = FakeHerdr({})
        self.issues = {}
        self.remote = {"etag": '"first"', "issues": self.issues}
        self.add_issue(7, cfg)

    def add_issue(self, n, cfg):
        self.table.dispatched(n, 0, config=str(cfg))
        self.table.save(self.state)
        self.herdr.screens[f"i{n}-claude-lead"] = WORK
        self.issues[n] = dict(number=n, state="open", labels=[], comments=0, history=[], updated_at=OLD)

    def poll(self, now=100):
        self.log.write_text("")
        (self.root / "remote").write_text(json.dumps(self.remote))
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = coordinator.main(self.argv + ["--once"], run=self.herdr, now=now, git=FakeGit())
        self.assertEqual(rc, 0, out.getvalue())
        self.calls = self.log.read_text().splitlines()
        return out.getvalue()

    def test_unchanged_fifteen_only_conditional_list(self):
        for n in range(8, 22):
            self.add_issue(n, self.root / "repo.toml")
        self.poll()
        self.assertTrue(self.calls)
        for now in (130, 160):
            self.assertEqual(self.poll(now), "")
            self.assertEqual(len(self.calls), 1, self.calls)
            self.assertRegex(self.calls[0], r"^api .*repos/o/r/issues\?")
            self.assertIn("state=all", self.calls[0])
            self.assertIn("sort=updated", self.calls[0])
            self.assertRegex(self.calls[0], r'(?i)if-none-match:\s*"first"')
