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
    with (root / "auth").open("a") as log:
        print("api user", file=log)
    print("lead")
    sys.exit()
cmd = unquote(" ".join(args))
with (root / "calls").open("a") as log:
    print(cmd, file=log)
data = json.loads((root / "remote").read_text())
if data.get("fail") and re.search(data["fail"], cmd):
    sys.exit(data["error"])
include = "-i" in args or "--include" in args


def emit(result, headers=()):
    if include:
        print("HTTP/2.0 200 OK")
        for line in headers:
            print(line)
        print()
    print(json.dumps([result] if "--slurp" in args else result))
    sys.exit()


def selected(result):
    fields = args[args.index("--json") + 1].split(",")
    emit({name: result[name] for name in fields})


if args[:2] == ["pr", "view"]:
    selected({"state": "OPEN", "headRefName": "fix/7-x"})
if re.search(r"repos/o/r/pulls/\d+", cmd):
    emit({"state": "open", "merged": False, "head": {"ref": "fix/7-x"}})
issues = data["issues"]
match = re.search(r"repos/o/r/issues/(\d+)|issue view (\d+)", cmd)
if match:
    number = next(x for x in match.groups() if x)
    issue = issues[number]
    history = issue.pop("history")
    if args[0] == "issue":
        web = [{"id": c["id"], "author": c["user"], "url": c["html_url"], "createdAt": c["created_at"],
                "body": c["body"]} for c in history]
        selected(dict(issue, state=issue["state"].upper(), comments=web, updatedAt=issue["updated_at"]))
    if "/comments" in cmd:
        since = re.search(r"since=([^& ]+)", cmd)
        emit([c for c in history if not since or c["updated_at"] >= since[1]])
    emit(issue)
if not re.search(r"repos/o/r/issues(\?| |$)", cmd):
    sys.exit("unexpected gh call: " + cmd)
sent = re.search(r'if-none-match:\s*(?:W/)?("[^"]*")', cmd, re.I)
if sent and sent[1] == data["etag"]:
    if include:
        print("HTTP/2.0 304 Not Modified")
        print("Etag: " + data["etag"] + "\n")
    print("gh: HTTP 304", file=sys.stderr)
    sys.exit(1)
page = sorted(issues.values(), key=lambda x: x["updated_at"], reverse=True)
link = 'Link: <https://api.github.com/repositories/1/issues?state=all&page=2>; rel="next"'
if data.get("paginate"):
    requested = re.search(r"per_page=(\d+)", cmd)
    size = int(requested[1]) if requested else 30
    index = re.search(r"\bpage=(\d+)", cmd)
    number = int(index[1]) if index else 1
    start = (number - 1) * size
    link = (f'Link: <https://api.github.com/repos/o/r/issues?state=all&sort=updated'
            f'&direction=desc&per_page={size}&page={number + 1}>; rel="next"'
            if start + size < len(page) else None)
    page = page[start:start + size]
for item in page:
    item.pop("history")
emit(page, ["Etag: W/" + data["etag"]] + ([link] if link else []))
'''

OLDER = "2026-01-01T00:00:00Z"
OLD = "2026-01-02T00:00:00Z"
NEW = "2026-01-03T00:00:00Z"
STALE = r"(?i)stale|舊|過期|未更新|非最新"
LABEL = [{"name": "needs-decision"}]
ASK = "lead 訊息（2026-01-03）：needs-decision\n\n收件者：owner（session message 只帶本留言連結）\n\n請決定"


class RealGhWatch(unittest.TestCase):
    def setUp(self):
        self.root = Path(_paths.tmpdir())
        gh = self.root / "gh"
        gh.write_text(f"#!{sys.executable}\n" + GH)
        gh.chmod(0o755)
        env = patch.dict(os.environ, WATCH_TEST=str(self.root), PATH=str(self.root) + os.pathsep + os.environ["PATH"])
        env.start()
        self.addCleanup(env.stop)
        self.cfg = self.root / "repo.toml"
        self.cfg.write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead"\n')
        self.state = state_file(str(self.root))
        self.table = coordinator.StatusTable()
        self.herdr = FakeHerdr({})
        self.issues = {}
        self.remote = {"etag": '"first"', "issues": self.issues}

    def remote_issue(self, n, stamp=OLD):
        self.issues[n] = dict(number=n, state="open", labels=[], comments=0, history=[], updated_at=stamp)

    def track(self, *numbers, stamp=OLD):
        for n in numbers:
            self.table.dispatched(n, 0, config=str(self.cfg))
            self.table.rows[n]["lead_command"] = f"python3 -I lead_run.py --issue {n} --slug demo"
            self.herdr.screens[f"i{n}-claude-lead"] = WORK
            self.remote_issue(n, stamp)
        self.table.save(self.state)

    def argv(self, state=None, ws=None):
        return ["watch", "--all", "--stuck", "--state", state or self.state, "--ws", str(ws or self.root)]

    def publish(self):
        (self.root / "calls").write_text("")
        (self.root / "auth").write_text("")
        (self.root / "remote").write_text(json.dumps(self.remote))

    def poll(self, now=100):
        self.publish()
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(out):
            rc = coordinator.main(self.argv() + ["--once"], run=self.herdr, now=now, git=FakeGit())
        self.assertEqual(rc, 0, out.getvalue())
        self.calls = (self.root / "calls").read_text().splitlines()
        return out.getvalue()

    def change(self, n, stamp, etag, **fields):
        self.issues[n].update(fields, updated_at=stamp)
        self.remote["etag"] = etag

    def comment(self, n, stamp, body=ASK):
        issue = self.issues[n]
        cid = n * 100 + len(issue["history"])
        url = f"https://example.invalid/o/r/issues/{n}#issuecomment-{cid}"
        issue["history"].append(dict(id=cid, user={"login": "lead"}, html_url=url,
                                     url=f"https://api.example.invalid/repos/o/r/issues/comments/{cid}",
                                     created_at=stamp, updated_at=stamp, body=body))
        issue.update(comments=len(issue["history"]), updated_at=stamp)
        return url

    def assert_not_read(self, *numbers):
        for n in numbers:
            self.assertNotRegex("\n".join(self.calls), rf"(issue view |issues/){n}\b")

    def assert_incremental(self):
        for call in self.calls:
            self.assertNotRegex(call, r"issue view .*comments")
            if "/comments" in call:
                self.assertIn("since=", call)

    def test_not_modified_exit_code_is_not_a_failure(self):
        self.track(*range(7, 22))
        self.poll()
        for now in (130, 160):
            out = self.poll(now)
            self.assertEqual(len(self.calls), 1, self.calls)
            self.assertRegex(self.calls[0], r"repos/o/r/issues\b")
            self.assertRegex(self.calls[0], r'(?i)if-none-match:\s*(W/)?"first"')
            self.assertEqual(out, "")

    def test_next_link_alone_does_not_force_full_refresh(self):
        self.track(7, 8)
        self.track(9, stamp=OLDER)
        self.poll()
        self.remote_issue(99, NEW)
        url = self.comment(8, NEW)
        self.change(8, NEW, '"second"', labels=LABEL)
        out = self.poll(130)
        self.assertIn("#8 需要決定 " + url, out)
        self.assert_not_read(7, 9, 99)
        self.assert_incremental()

    def test_failed_issue_read_is_stale_and_retried(self):
        self.track(7, 8)
        self.track(9, stamp=OLDER)
        self.poll()
        url = self.comment(7, NEW)
        self.change(7, NEW, '"second"', labels=LABEL)
        self.remote.update(fail=r"(issue view |issues/)7\b", error="gh: HTTP 502")
        out = self.poll(130)
        self.assertNotIn("#7 需要決定", out)
        self.assertRegex(out, STALE)
        del self.remote["fail"]
        out = self.poll(160)
        self.assertIn("#7 需要決定 " + url, out)
        self.assertNotRegex(out, STALE)
        self.assert_not_read(8, 9)

    def test_failed_issue_read_does_not_block_other_reports(self):
        self.track(7, 8)
        self.track(9, stamp=OLDER)
        self.poll()
        blocked = self.comment(7, NEW)
        self.change(7, NEW, '"second"', labels=LABEL)
        reported = self.comment(8, NEW)
        self.change(8, NEW, '"second"', labels=LABEL)
        self.remote.update(fail=r"(issue view |issues/)7\b", error="gh: Not Found (HTTP 404)")
        out = self.poll(130)
        self.assertIn("#8 需要決定 " + reported, out)
        self.assertNotIn("#7 需要決定", out)
        self.assertRegex(out, STALE)
        del self.remote["fail"]
        out = self.poll(160)
        self.assertIn("#7 需要決定 " + blocked, out)
        self.assert_not_read(8, 9)

    def test_rate_limit_does_not_delay_stuck_detection(self):
        self.track(7)
        self.poll()
        self.remote.update(fail=".", error="gh: API rate limit exceeded for user ID 1. (HTTP 403)")
        out = self.poll(3700)
        self.assertIn("#7 疑似卡住", out)
        self.assertEqual(len(self.calls), 1, self.calls)
        self.assertRegex(out, STALE)

    def test_same_second_update_beyond_unchanged_page_entry(self):
        self.remote["paginate"] = True
        self.remote_issue(99, NEW)
        for n in range(100, 199):
            self.remote_issue(n, OLDER)
        self.track(7)
        self.poll()
        for n in range(100, 199):
            self.remote_issue(n, NEW)
        url = self.comment(7, NEW)
        self.change(7, NEW, '"second"', labels=LABEL)
        self.assertIn("#7 需要決定 " + url, self.poll(130))

    def test_same_second_close_after_unchanged_page_tail(self):
        import handoff
        self.remote["paginate"] = True
        self.remote_issue(99, OLD)
        self.track(7, stamp=OLDER)
        url = self.comment(7, OLDER, handoff.skeleton("report", "supervisor", 7, 12, "abcdef0", "1234567890abcdef"))
        self.assertNotIn("#7 完成", self.poll())
        for n in range(100, 199):
            self.remote_issue(n, NEW)
        self.change(7, OLD, '"second"', state="closed")
        self.assertIn("#7 完成 " + url, self.poll(130))

    def test_equal_timestamp_across_rounds_is_reported(self):
        self.track(7, 8, 10)
        self.track(9, stamp=OLDER)
        self.poll()
        first = self.comment(7, NEW)
        self.change(7, NEW, '"second"', labels=LABEL)
        late_label = self.comment(10, NEW)
        out = self.poll(130)
        self.assertIn("#7 需要決定 " + first, out)
        self.assertNotIn("#10", out)
        self.assert_not_read(8, 9)
        second = self.comment(8, NEW)
        self.change(8, NEW, '"third"', labels=LABEL)
        self.change(10, NEW, '"third"', labels=LABEL)
        out = self.poll(160)
        self.assertIn("#8 需要決定 " + second, out)
        self.assertIn("#10 需要決定 " + late_label, out)
        self.assertNotIn("#7 ", out)
        self.assert_not_read(9)

    def test_close_after_handoff_is_reported_incrementally(self):
        import handoff
        self.track(7, 8)
        self.track(9, stamp=OLDER)
        url = self.comment(7, OLD, handoff.skeleton("report", "supervisor", 7, 12, "abcdef0", "1234567890abcdef"))
        self.assertNotIn("#7 完成", self.poll())
        self.change(7, NEW, '"second"', state="closed")
        out = self.poll(130)
        self.assertIn("#7 完成 " + url, out)
        self.assert_not_read(8, 9)
        self.assert_incremental()

    def test_watch_lock_covers_only_the_same_state_file(self):
        import select
        import subprocess
        herdr = self.root / "herdr"
        herdr.write_text(f"#!{sys.executable}\n" + """print('{"result":{"agents":[]}}')\n""")
        herdr.chmod(0o755)
        self.track(7)
        self.comment(7, OLD)
        self.issues[7]["labels"] = LABEL
        other_ws = self.root / "other_ws"
        other_state = state_file(str(other_ws))
        self.table.save(other_state)
        (self.root / "sub").mkdir()
        alias = str(self.root / "sub" / ".." / ".box" / "coord" / "state.json")
        self.publish()
        base = [sys.executable, "-I", coordinator.__file__]

        def run(*args):
            return subprocess.run([*base, *args], capture_output=True, text=True, timeout=20)

        with subprocess.Popen([*base, *self.argv()], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True) as first:
            try:
                self.assertTrue(select.select([first.stdout], [], [], 20)[0])
                self.assertIn("#7 需要決定", first.stdout.readline())
                self.publish()
                same = run(*self.argv(alias), "--once")
                queries = (self.root / "calls").read_text() + (self.root / "auth").read_text()
                other = run(*self.argv(other_state, other_ws), "--once")
                pause = run("pause", "--state", self.state, "--issue", "7", "--reason", "等待決定")
                self.assertIsNone(first.poll())
            finally:
                first.kill()
                first.wait(timeout=5)
        self.assertEqual(other.returncode, 0, other.stderr)
        self.assertIn("#7 需要決定", other.stdout)
        self.assertEqual(pause.returncode, 0, pause.stderr)
        self.assertIn(str(first.pid), same.stdout + same.stderr)
        self.assertEqual(queries, "")
