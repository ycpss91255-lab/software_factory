import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_lead_fetch_wait import RecoveredFetchScreens


class GitFailures(RecoveredFetchScreens):
    def __init__(self, error, count):
        super().__init__()
        self.failures = {}
        self.error = error
        self.remaining = count

    def run(self, argv, **kw):
        if argv[0] == "git" and "fetch" in argv:
            self.fetches += 1
            if self.fetches > 62:
                raise AssertionError("超過等待上限")
            if self.remaining:
                self.remaining -= 1
                return subprocess.CompletedProcess(argv, 128, "", self.error)
            return subprocess.CompletedProcess(argv, 0, "", "")
        return super().run(argv, **kw)


class FetchTransientTest(ApprovalCase):
    def fetch(self, error, count=1):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "worktree", "7", "demo").mkdir(parents=True)
        self.screen = GitFailures(error, count)
        return self.cli(tmp)

    def wait(self, seconds):
        if self.screen.fetches:
            self.screen.waits.append(seconds)
        super().wait(seconds)

    def test_git_transport_recovers(self):
        for reason in ("The requested URL returned error: 503",
                       "Failed to connect to example.invalid port 443",
                       "Connection timed out"):
            with self.subTest(reason=reason):
                rc, result = self.fetch(f"fatal: unable to access 'https://example.invalid/r/': {reason}")
                self.assertEqual(self.screen.waits.count(60), 1)
                self.assertEqual(self.screen.fetches, 2)
                self.assertEqual(rc, 0, result)

    def test_server_error_exhausts_budget(self):
        rc, result = self.fetch("fatal: The requested URL returned error: 502", 62)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(self.screen.fetches, 62)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])

    def test_permanent_failure_reports_redacted_reason_without_retry(self):
        for reason in ("The requested URL returned error: 403",
                       "The requested URL returned error: 401",
                       "Repository not found"):
            with self.subTest(reason=reason):
                url = "https://fixture:dummy-secret@example.invalid/timeout-503/r"
                error = f"fatal: unable to access '{url}': {reason}\nrefs/heads/timeout-503"
                rc, result = self.fetch(error)
                self.assertEqual(self.screen.fetches, 1)
                self.assertEqual(self.screen.waits, [])
                self.assertNotEqual(rc, 0)
                self.assertNotIn("dummy-secret", str(result) + str(self.screen.comments))
                self.assertIn(reason, "\n".join(self.screen.comments))
                if reason.endswith(("401", "403")):
                    self.assertIn("ready-for-human", result["report"])

    def test_plain_forbidden_includes_git_reason(self):
        reason = "The requested URL returned error: 403"
        rc, result = self.fetch(f"fatal: {reason}")
        self.assertNotEqual(rc, 0)
        self.assertIn(reason, "\n".join(self.screen.comments))
        self.assertIn("ready-for-human", result["report"])
