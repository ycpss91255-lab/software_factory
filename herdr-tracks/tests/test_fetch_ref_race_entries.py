import io
import json
import os
import subprocess
import time
from contextlib import redirect_stdout
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import _paths
import cleanup
from test_approve_in_process import ApprovalCase, Screens


ERROR = "error: fetching ref refs/remotes/origin/agent failed: incorrect old value provided"
LIMIT = 62
REAL_RUN = subprocess.run
PROCESS_CLOCK = SimpleNamespace(sleep=time.sleep)
SCRIPTS = Path(__file__).resolve().parents[2] / "worktree-tools" / "scripts"
HEAD = "a" * 40
PR = json.dumps(dict(state="MERGED", headRefOid=HEAD, baseRefName="agent", mergeCommit=dict(oid=HEAD)))
SHIMS = {
    "git": f"""
for arg; do
  case "$arg" in
    fetch)
      echo "fetch $*" >> "$RACE_LOG"
      count=$(grep -c '^fetch' "$RACE_LOG")
      [ "$count" -le "$RACE_FAILURES" ] || exit 0
      printf 'attempt=%s\\n%s\\n' "$count" "$RACE_ERROR" >&2
      exit "$RACE_EXIT" ;;
    symbolic-ref) echo agent; exit 0 ;;
    rev-parse) echo {HEAD}; exit 0 ;;
    rev-list) echo 0; exit 0 ;;
    show-ref) exit 1 ;;
    worktree) echo created >> "$RACE_LOG"; exit 0 ;;
  esac
done
""",
    "sleep": 'echo "wait $1" >> "$RACE_LOG"\n',
    "prune": 'echo pruned >> "$RACE_LOG"\n',
    "herdr": """echo '{"result":{"tabs":[],"agents":[]}}'\n""",
    "gh": f"""
case "$1 $2" in
  "auth token") echo fixture ;;
  "pr view") echo '{PR}' ;;
  "issue view") echo '{{"state":"CLOSED","comments":[]}}' ;;
  *) exit 1 ;;
esac
""",
}


class EntryScreens(Screens):
    def __init__(self, entry, tmp, failures, error, code):
        super().__init__({})
        self.entry = entry
        self.bin = Path(tmp, "bin")
        self.bin.mkdir()
        for name, script in SHIMS.items():
            path = self.bin / name
            path.write_text("#!/bin/sh\n" + script)
            path.chmod(0o700)
        self.log = Path(tmp, "race.log")
        self.log.write_text("")
        self.env = dict(PATH=f"{self.bin}:{os.environ['PATH']}", HOME=str(tmp), RACE_LOG=str(self.log),
                        RACE_FAILURES=str(failures), RACE_ERROR=error, RACE_EXIT=str(code))

    def lines(self, kind):
        return [line for line in self.log.read_text().splitlines() if line.split()[0] == kind]

    def steps(self):
        steps = []
        waited = False
        for line in self.log.read_text().splitlines():
            step = line.split()[0]
            if step == "wait":
                waited = True
                continue
            if waited and steps[-1:] == ["fetch"] and step == "fetch":
                steps.append("wait")
            steps.append(step)
            waited = False
        return steps

    def waited_in(self, start):
        return sum(float(line.split()[1]) for line in self.lines("wait")[start:])

    def run(self, argv, **kw):
        absent = {"show-ref": 1, "ls-remote": 2}.get(argv[1]) if argv[0] == "git" else None
        if absent:
            return subprocess.CompletedProcess(argv, absent, b"", b"")
        if argv[0] == "git" and "rev-parse" in argv:
            return subprocess.CompletedProcess(argv, 0, HEAD if kw.get("text") else HEAD.encode(), "")
        if not any(str(arg).endswith("/" + self.entry) for arg in argv):
            return super().run(argv, **kw)
        start = len(self.lines("wait"))
        with mock.patch.dict(os.environ, self.env), mock.patch("subprocess.time", PROCESS_CLOCK):
            done = self.add(argv) if self.entry == "worktree-add.sh" else self.clean(argv)
        if self.waited_in(start) > kw["timeout"]:
            raise subprocess.TimeoutExpired(argv, kw["timeout"])
        return done

    def add(self, argv):
        at = next(i for i, arg in enumerate(argv) if str(arg).endswith("/worktree-add.sh"))
        return REAL_RUN([*argv[:at], str(SCRIPTS / "worktree-add.sh"), *argv[at + 1:]],
                        capture_output=True, text=True, timeout=60)

    def clean(self, argv):
        at = next(i for i, arg in enumerate(argv) if str(arg).endswith("/cleanup.py"))
        args = list(argv[at + 1:])
        args[args.index("--prune") + 1] = str(self.bin / "prune")
        out = io.StringIO()
        with mock.patch("subprocess.run", REAL_RUN), redirect_stdout(out):
            code = cleanup.main(args)
        return subprocess.CompletedProcess(argv, code, out.getvalue(), "")


class RefRaceEntriesTest(ApprovalCase):
    def wait(self, seconds):
        if seconds > 0:
            with self.screen.log.open("a") as log:
                log.write(f"wait {seconds}\n")
        super().wait(seconds)

    def enter(self, entry, failures, error=ERROR, code=1):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "src", ".git").mkdir(parents=True)
        self.screen = EntryScreens(entry, tmp, failures, error, code)
        return self.cli(tmp)

    def reports(self, result):
        return "\n".join(self.screen.comments + [json.dumps(result, ensure_ascii=False)])

    def recovers(self, entry, finished):
        rc, result = self.enter(entry, 1)
        self.assertEqual(self.screen.steps(), ["fetch", "wait", "fetch", finished], self.reports(result))
        first, second = self.screen.lines("fetch")
        self.assertEqual(first, second)
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")

    def stops(self, entry, finished):
        rc, result = self.enter(entry, LIMIT)
        attempts = len(self.screen.lines("fetch"))
        self.assertGreater(attempts, 1, self.reports(result))
        self.assertLessEqual(attempts, LIMIT)
        self.assertNotIn(finished, self.screen.steps())
        self.assertNotEqual(rc, 0, result)
        self.assertIn(f"attempt={attempts}", self.reports(result))
        self.assertIn("incorrect old value provided", self.reports(result))

    def test_worktree_creation_retries_after_wait(self):
        self.recovers("worktree-add.sh", "created")

    def test_worktree_creation_stops_with_last_error(self):
        self.stops("worktree-add.sh", "created")

    def test_cleanup_retries_after_wait(self):
        self.recovers("cleanup.py", "pruned")

    def test_cleanup_stops_with_last_error(self):
        self.stops("cleanup.py", "pruned")

    def test_permanent_errors_are_not_retried(self):
        for entry, finished in (("worktree-add.sh", "created"), ("cleanup.py", "pruned")):
            for error in ("fatal: Authentication failed for 'https://example.invalid/r/'",
                          "fatal: unable to access 'https://example.invalid/r/': The requested URL returned error: 403",
                          "fatal: couldn't find remote ref refs/heads/agent"):
                with self.subTest(entry=entry, error=error):
                    rc, result = self.enter(entry, LIMIT, error, 128)
                    self.assertEqual(self.screen.steps(), ["fetch"], self.reports(result))
                    self.assertNotEqual(rc, 0, result)
                    self.assertEqual(result["status"], "blocked")
