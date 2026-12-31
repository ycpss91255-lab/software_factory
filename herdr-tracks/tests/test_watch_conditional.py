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
from init_helpers import state_file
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
if args[:2] == ["pr", "view"]:
    print(json.dumps({"state": "OPEN"}))
    sys.exit()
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
        self.state = state_file(str(self.root))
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

    def comment(self, n, stamp, body=None):
        issue = self.issues[n]
        cid = n * 100 + len(issue["history"])
        url = f"https://example.invalid/o/r/issues/{n}#issuecomment-{cid}"
        author = {"login": "lead"}
        issue["history"].append(dict(id=cid, user=author, author=author, url=url, html_url=url,
                                     createdAt=stamp, created_at=stamp, updated_at=stamp,
                                     body=body or "lead 訊息（2026-01-02）：needs-decision\n\n收件者：owner（session message 只帶本留言連結）\n\n請決定"))
        issue.update(comments=len(issue["history"]), updated_at=stamp)
        return url

    def test_equal_timestamp_comment_and_label_only_fetch_deltas(self):
        for n in (8, 9, 10):
            self.add_issue(n, self.root / "repo.toml")
        self.table.rows[10]["state"] = "完成"
        self.table.save(self.state)
        label = [{"name": "needs-decision"}]
        self.issues[7]["labels"] = label
        self.comment(7, OLD, "先前留言")
        previous = self.comment(8, OLD)
        self.poll()
        self.remote["etag"] = '"second"'
        latest = self.comment(7, NEW)
        self.issues[8].update(labels=label, updated_at=NEW)
        self.issues[10]["updated_at"] = NEW
        self.remote["page"] = [self.issues[n] for n in (7, 8, 10, 9)]
        out = self.poll(130)
        self.assertIn("#7 需要決定 " + latest, out)
        self.assertIn("#8 需要決定 " + previous, out)
        calls = "\n".join(self.calls)
        self.assertNotRegex(calls, r"(issue view |issues/)(9|10)\b")
        self.assertNotRegex(calls, r"issue view .*comments")
        self.assertRegex(calls, r"issues/7/comments.*since=" + OLD)

    def test_full_refresh_on_missing_validator_and_page_gap(self):
        import handoff
        body = handoff.skeleton("report", "supervisor", 7, 12, "abcdef0", "1234567890abcdef")
        url = self.comment(7, OLD, body)
        del self.remote["etag"]
        self.assertNotIn("#7 完成", self.poll())
        first = self.calls
        self.remote["etag"] = '"baseline"'
        self.poll(130)
        second = self.calls
        self.remote.update(etag='"overflow"', link='<https://api.github.com/repos/o/r/issues?page=2>; rel="next"',
                           page=[dict(number=n, updated_at="2026-01-03T00:00:00Z", state="open",
                                      labels=[], comments=0) for n in range(100, 200)])
        self.issues[7].update(state="closed", updated_at=NEW)
        self.assertIn("#7 完成 " + url, self.poll(160))
        for calls in (first, second, self.calls):
            self.assertRegex("\n".join(calls), r"api .*repos/o/r/issues\?")
            self.assertRegex("\n".join(calls), r"issue view 7 .*comments|issues/7/comments")
            self.assertNotRegex("\n".join(calls), r"issues/7/comments.*since=")

    def test_failed_request_marks_stale_and_still_detects_stuck(self):
        self.poll()
        self.remote["error"] = "HTTP 403 rate limit exceeded Retry-After: 99999"
        out = self.poll(3700)
        self.assertTrue(self.calls)
        self.assertIn("#7 疑似卡住", out)
        self.assertRegex(out, r"(?i)stale|舊|過期|未更新|非最新")

    def test_single_watcher_releases_after_kill(self):
        import select
        import subprocess
        herdr = self.root / "herdr"
        herdr.write_text(f"#!{sys.executable}\n" + """print('{"result":{"agents":[]}}')\n""")
        herdr.chmod(0o755)
        self.issues[7]["labels"] = [{"name": "needs-decision"}]
        self.comment(7, OLD)
        (self.root / "remote").write_text(json.dumps(self.remote))
        cmd = [sys.executable, "-I", coordinator.__file__, *self.argv]

        def once():
            return subprocess.run(cmd + ["--once"], capture_output=True, text=True, timeout=10)

        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as first:
            try:
                self.assertTrue(select.select([first.stdout], [], [], 10)[0])
                self.assertIn("#7 需要決定", first.stdout.readline())
                self.log.write_text("")
                other = once()
                calls = self.log.read_text()
                self.assertIsNone(first.poll())
            finally:
                first.kill()
                first.wait(timeout=5)
        self.log.write_text("")
        restarted = once()
        self.assertEqual(restarted.returncode, 0, restarted.stderr)
        self.assertTrue(self.log.read_text())
        self.assertGreaterEqual(other.returncode, 0)
        self.assertIn(str(first.pid), other.stdout + other.stderr)
        self.assertEqual(calls, "")
