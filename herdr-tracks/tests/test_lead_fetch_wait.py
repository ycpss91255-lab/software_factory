import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_lead_merge_wait import MergeScreens
from test_merge_stale_base import QueryScreens


class FetchScreens(MergeScreens):
    def __init__(self):
        super().__init__()
        self.fetches = 0

    def run(self, argv, **kw):
        if argv[0] == "git":
            if "fetch" in argv:
                self.fetches += 1
                if self.fetches > 62:
                    raise AssertionError("git fetch 超過等待上限仍重試")
                return subprocess.CompletedProcess(argv, 128, "", "fatal: Connection timed out")
            replies = {"status": "", "rev-parse": "b" * 40, "branch": "feat/7-demo"}
            return subprocess.CompletedProcess(argv, 0, replies[argv[4]], "")
        return super().run(argv, **kw)


class RecoveredFetchScreens(QueryScreens):
    def __init__(self):
        super().__init__()
        self.failures = {"pr merge": 40}
        self.fetches = 0
        self.head = "b" * 40

    def run(self, argv, **kw):
        if argv[0] != "git":
            return super().run(argv, **kw)
        if "fetch" in argv:
            self.fetches += 1
            if self.fetches <= 40:
                return subprocess.CompletedProcess(argv, 128, "", "fatal: Connection timed out")
        if "--ff-only" in argv:
            self.head = "a" * 40
        replies = {"rev-parse": self.head, "branch": "feat/7-demo"}
        out = replies.get(argv[4], "")
        return subprocess.CompletedProcess(argv, 0, out if kw.get("text") else out.encode(), "")


class FetchWaitTest(ApprovalCase):
    def test_recovered_fetch_resets_merge_budget(self):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "worktree", "7", "demo").mkdir(parents=True)
        self.screen = RecoveredFetchScreens()
        self.completed(tmp)
        self.assertEqual(self.screen.waits.count(60), 80)
        self.assertEqual(self.screen.fetches, 41)
        self.assertEqual(self.screen.failed, ["pr merge"] * 40)
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.final_calls, 1)
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.events, [])

    def wait(self, seconds):
        if self.screen.fetches:
            self.screen.waits.append(seconds)
        super().wait(seconds)

    def test_fetch_timeout_before_review_escalates_after_one_hour_budget(self):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "worktree", "7", "demo").mkdir(parents=True)
        self.screen = FetchScreens()
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(self.screen.fetches, 62)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])
        self.assertIn("3660", result["detail"])
        self.assertFalse(self.screen.reviewed)
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.events, [])
