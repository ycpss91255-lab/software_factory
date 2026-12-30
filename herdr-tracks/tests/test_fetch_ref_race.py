import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_fetch_transient import BaseFetchFailure, GitFailures


ERROR = "error: fetching ref refs/remotes/origin/agent failed: incorrect old value provided"


class RefRace(GitFailures):
    def __init__(self, persistent=False):
        super().__init__(ERROR, 0)
        self.steps = []
        self.persistent = persistent
        self.commands = []

    def run(self, argv, **kw):
        if argv[0] == "git" and "fetch" in argv:
            self.commands.append(argv[argv.index("fetch"):])
            attempt = len(self.commands)
            if attempt > 62:
                raise AssertionError("超過既有 fetch 等待上限")
            self.steps.append("fetch")
            if attempt == 1 or self.persistent:
                return subprocess.CompletedProcess(argv, 1, "", f"attempt={attempt}\n{ERROR}")
            return subprocess.CompletedProcess(argv, 0, "", "")
        return super().run(argv, **kw)


class RefRaceTest(ApprovalCase):
    def wait(self, seconds):
        if seconds > 0 and self.screen.steps[-1:] == ["fetch"]:
            self.screen.steps.append("wait")
        super().wait(seconds)

    def review(self, persistent=False):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "worktree", "7", "demo").mkdir(parents=True)
        self.screen = RefRace(persistent)
        return self.cli(tmp)

    def test_review_retries_same_refs_after_wait(self):
        rc, result = self.review()
        self.assertEqual(len(self.screen.commands), 2, result)
        self.assertEqual(self.screen.commands[0], self.screen.commands[1])
        self.assertEqual(self.screen.steps[:3], ["fetch", "wait", "fetch"])
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.final_calls, 1)

    def test_persistent_race_stops_with_last_error(self):
        rc, result = self.review(persistent=True)
        attempts = len(self.screen.commands)
        self.assertGreater(attempts, 1, result)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])
        reports = self.screen.comments + [result.get("detail", "")]
        self.assertTrue(any(f"attempt={attempts}" in report and ERROR in report for report in reports))
        self.assertEqual(self.screen.final_calls, 0)

    def test_base_retry_precedes_comparison(self):
        self.screen = BaseFetchFailure()
        self.screen.error = ERROR
        self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.steps, ["builder", "fetch", "wait", "fetch", "rev-list", "builder"])
