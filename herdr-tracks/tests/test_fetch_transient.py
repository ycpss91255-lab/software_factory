import io
import json
import subprocess
import threading
from contextlib import redirect_stderr
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase, OtherTeamCase, Screens
from test_lead_fetch_wait import RecoveredFetchScreens
from test_lead_run import ok
from test_lead_sync_escalation import SyncLogin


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

    def test_fetch_http_429_recovers(self):
        rc, result = self.fetch("error: RPC failed; HTTP 429 curl 22 The requested URL returned error: 429")
        self.assertEqual(self.screen.waits.count(60), 1, result)
        self.assertEqual(self.screen.fetches, 2)
        self.assertEqual(rc, 0, result)

    def test_rate_limited_url_recovers_unless_failure_is_permanent(self):
        limited = "fatal: unable to access 'https://example.invalid/r/': The requested URL returned error: 429"
        with self.subTest("只有 429"):
            rc, result = self.fetch(limited)
            self.assertEqual(self.screen.waits.count(60), 1, result)
            self.assertEqual(self.screen.fetches, 2)
            self.assertEqual(rc, 0, result)
        missing = "fatal: repository 'https://example.invalid/r/' not found"
        rpc_limited = "error: RPC failed; HTTP 429 curl 22 The requested URL returned error: 429"
        for error, reason, label in (
                (missing, "not found", "needs-coordinator"),
                (f"{rpc_limited}\n{missing}", "not found", "needs-coordinator"),
                (f"{rpc_limited}\nfatal: The requested URL returned error: 404", "error: 404", "needs-coordinator"),
                (f"{rpc_limited}\nfatal: The requested URL returned error: 401", "error: 401", "ready-for-human"),
                (f"{rpc_limited}\nfatal: The requested URL returned error: 403", "error: 403", "ready-for-human")):
            with self.subTest(error=error):
                rc, result = self.fetch(error)
                self.assertEqual(self.screen.fetches, 1, result)
                self.assertEqual(self.screen.waits, [])
                self.assertNotEqual(rc, 0)
                self.assertIn(reason, "\n".join(self.screen.comments))
                self.assertIn(label, result["report"])

    def test_interrupted_connection_recovers(self):
        for error in ("fatal: SSL_ERROR_SYSCALL in connection to example.invalid:443",
                      "fatal: early EOF",
                      "fatal: Connection was reset",
                      "fatal: No route to host"):
            with self.subTest(error=error):
                rc, result = self.fetch(error)
                self.assertEqual(self.screen.waits.count(60), 1, result)
                self.assertEqual(self.screen.fetches, 2)
                self.assertEqual(rc, 0, result)

    def test_empty_server_reply_recovers(self):
        rc, result = self.fetch("fatal: unable to access 'https://example.invalid/r/': Empty reply from server")
        self.assertEqual(self.screen.waits.count(60), 1, result)
        self.assertEqual(self.screen.fetches, 2)
        self.assertEqual(rc, 0, result)

    def test_disconnect_recovers_unless_access_is_forbidden(self):
        for error in ("fatal: the remote end hung up unexpectedly",
                      "fatal: unable to access 'https://example.invalid/r/': end of response with 966 bytes missing"):
            with self.subTest(error=error):
                rc, result = self.fetch(error)
                self.assertEqual(self.screen.waits.count(60), 1, result)
                self.assertEqual(self.screen.fetches, 2)
                self.assertEqual(rc, 0, result)
        with self.subTest("403 後斷線"):
            rc, result = self.fetch("error: RPC failed; HTTP 403 curl 22 The requested URL returned error: 403\n"
                                    "fatal: the remote end hung up unexpectedly")
            self.assertEqual(self.screen.fetches, 1)
            self.assertEqual(self.screen.waits, [])
            self.assertNotEqual(rc, 0)
            self.assertIn("ready-for-human", result["report"])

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

    def test_forbidden_redacts_password_with_apostrophe(self):
        reason = "The requested URL returned error: 403"
        url = "https://fixture:dummy'private-tail@example.invalid/r/"
        rc, result = self.fetch(f"fatal: unable to access '{url}': {reason}")
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.screen.waits, [])
        self.assertIn("ready-for-human", result["report"])
        comments = "\n".join(self.screen.comments)
        self.assertIn(reason, comments)
        for fragment in ("dummy", "private-tail", "example.invalid"):
            self.assertNotIn(fragment, comments + str(result))

    def test_forbidden_redacts_basic_authorization(self):
        reason = "The requested URL returned error: 403"
        credential = "Zml4dHVyZTpkdW1teQ=="
        log = io.StringIO()
        with redirect_stderr(log):
            rc, result = self.fetch(f"Authorization: Basic {credential}\nfatal: {reason}")
        self.assertNotEqual(rc, 0)
        self.assertEqual(self.screen.waits, [])
        self.assertIn("ready-for-human", result["report"])
        comments = "\n".join(self.screen.comments)
        self.assertIn(reason, comments)
        for channel, output in (("comments", comments), ("result", str(result)), ("stderr", log.getvalue())):
            with self.subTest(channel=channel):
                self.assertNotIn(credential, output)

    def test_plain_forbidden_includes_git_reason(self):
        reason = "The requested URL returned error: 403"
        rc, result = self.fetch(f"fatal: {reason}")
        self.assertNotEqual(rc, 0)
        self.assertIn(reason, "\n".join(self.screen.comments))
        self.assertIn("ready-for-human", result["report"])

    def test_account_failure_needs_human_without_retry(self):
        for reason in ("Authentication failed for", "could not read Username for"):
            with self.subTest(reason=reason):
                rc, result = self.fetch(f"fatal: {reason} 'https://example.invalid/r/'")
                self.assertEqual(self.screen.fetches, 1)
                self.assertEqual(self.screen.waits, [])
                self.assertNotEqual(rc, 0)
                self.assertIn(reason, "\n".join(self.screen.comments))
                self.assertIn("ready-for-human", result["report"])

    def test_fetch_command_timeout_recovers(self):
        tmp = _paths.tmpdir()
        Path(tmp, "p_ws", "worktree", "7", "demo").mkdir(parents=True)
        self.screen = GitFailures("", 0)
        run = self.screen.run

        def expire_once(argv, **kw):
            result = run(argv, **kw)
            if argv[0] == "git" and "fetch" in argv and self.screen.fetches == 1:
                raise subprocess.TimeoutExpired(argv, kw["timeout"])
            return result

        self.screen.run = expire_once
        rc, result = self.cli(tmp)
        self.assertEqual(self.screen.waits.count(60), 1)
        self.assertEqual(self.screen.fetches, 2)
        self.assertEqual(rc, 0, result)

    def test_names_do_not_change_failure_kind(self):
        with self.subTest("分支名稱含 timeout-503"):
            reason = "couldn't find remote ref"
            rc, result = self.fetch(f"fatal: {reason} refs/heads/timeout-503")
            self.assertEqual(self.screen.fetches, 1)
            self.assertEqual(self.screen.waits, [])
            self.assertNotEqual(rc, 0)
            self.assertIn(reason, "\n".join(self.screen.comments))
        with self.subTest("網址含 403"):
            rc, result = self.fetch("fatal: unable to access 'https://example.invalid/fix-403/r/': "
                                    "The requested URL returned error: 503")
            self.assertEqual(self.screen.waits.count(60), 1)
            self.assertEqual(self.screen.fetches, 2)
            self.assertEqual(rc, 0, result)

    def test_rejected_branch_name_does_not_trigger_retry(self):
        for name in ("timeout", "fix-connection"):
            with self.subTest(name=name):
                rc, result = self.fetch("From https://example.invalid/r\n"
                                        f" ! [rejected]        {name} -> origin/{name}  (non-fast-forward)")
                self.assertEqual(self.screen.fetches, 1, result)
                self.assertEqual(self.screen.waits, [])
                self.assertNotEqual(rc, 0)
                self.assertIn("non-fast-forward", "\n".join(self.screen.comments))

    def test_ssh_source_name_does_not_trigger_retry(self):
        rc, result = self.fetch("From example.invalid:o/fix-connection\n"
                                " ! [rejected]        main       -> origin/main  (non-fast-forward)")
        self.assertEqual(self.screen.fetches, 1, result)
        self.assertEqual(self.screen.waits, [])
        self.assertNotEqual(rc, 0)
        self.assertIn("non-fast-forward", "\n".join(self.screen.comments))

    def test_exhausted_retries_keep_credentials_out_of_output(self):
        log = io.StringIO()
        with redirect_stderr(log):
            rc, result = self.fetch("fatal: unable to access 'https://fixture:dummy-secret@example.invalid/r/': "
                                    "The requested URL returned error: 503", 62)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(rc, 3, result)
        self.assertNotIn("dummy-secret", str(result) + str(self.screen.comments) + log.getvalue())


class BaseFetchFailure(GitFailures):
    def __init__(self):
        super().__init__("fatal: The requested URL returned error: 503", 1)
        self.head = "a" * 40
        self.steps = []

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        if name.endswith("-review-final"):
            fixes = dict(verdict="fixes", summary="分支落後", fixes=["請合併目標分支"], return_reasons=["behind_base"])
            return 0, json.dumps(ok(fixes)[1])
        if name.endswith("-builder"):
            self.steps.append("builder")
        return super().drive(argv)

    def run(self, argv, **kw):
        if argv[0] == "git" and "rev-list" in argv:
            self.steps.append("rev-list")
            return subprocess.CompletedProcess(argv, 0, "1", "")
        if argv[0] == "git" and "fetch" in argv:
            self.steps.append("fetch")
        return super().run(argv, **kw)


class BaseFetchTest(ApprovalCase):
    def wait(self, seconds):
        if seconds == 60:
            self.screen.steps.append("wait")
        super().wait(seconds)

    def test_base_fetch_recovers_before_return_to_builder(self):
        self.screen = BaseFetchFailure()
        self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.steps, ["builder", "fetch", "wait", "fetch", "rev-list", "builder"])


class SyncFailure(SyncLogin):
    updates = 0

    def run(self, argv, **kw):
        if argv[:4] == ["gh", "api", "-X", "PUT"] and argv[4].endswith("/update-branch"):
            self.updates += 1
            if self.updates == 1:
                return subprocess.CompletedProcess(argv, 1, "", "HTTP 503")
        return super().run(argv, **kw)


class SyncedHeadFailure(Screens):
    def __init__(self):
        super().__init__({})
        self.updates = 0
        self.head_failures = 1

    def drive(self, argv):
        return super().drive([arg.removesuffix("-r2") for arg in argv])

    def run(self, argv, **kw):
        if argv[:4] == ["gh", "api", "-X", "PUT"] and argv[4].endswith("/update-branch"):
            self.updates += 1
            if self.updates > 1:
                return subprocess.CompletedProcess(argv, 1, "", "HTTP 422: expected head sha mismatch")
            return subprocess.CompletedProcess(argv, 0, '{"message":"Updating pull request branch."}', "")
        if self.updates and self.head_failures and argv[:3] == ["gh", "pr", "view"]:
            self.head_failures -= 1
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 503")
        if self.updates and argv[0] == "git" and argv[-2:] == ["rev-parse", "HEAD"]:
            return subprocess.CompletedProcess(argv, 0, "b" * 40, "")
        return super().run(argv, **kw)

    def gh(self, args, env):
        if args[0] == "api" and "/compare/" in args[1]:
            return json.dumps(dict(behind_by=0 if self.updates else 1))
        if not self.updates:
            return super().gh(args, env)
        old, new = "a" * 40, "b" * 40
        return super().gh([arg.replace(new, old) for arg in args], env).replace(old, new)


class SyncedHeadTest(ApprovalCase):
    def wait(self, seconds):
        if seconds == 60:
            self.waits += 1
        super().wait(seconds)

    def test_head_read_failure_after_update_does_not_repeat_update(self):
        self.screen = SyncedHeadFailure()
        self.waits = 0
        rc, result = self.cli(_paths.tmpdir())
        self.assertEqual(self.screen.head_failures, 0)
        self.assertEqual(self.waits, 1)
        self.assertEqual(self.screen.updates, 1, result)
        self.assertEqual(rc, 0, result)


class GateWaiting(BaseException):
    pass


class Contender(OtherTeamCase):
    def wait(self, seconds):
        if seconds == 0.2:
            raise GateWaiting
        super().wait(seconds)


class SyncWaitTest(ApprovalCase):
    def wait(self, seconds):
        if self.screen.updates == 1 and seconds == 60:
            threading.Event().wait(0.3)
            contender = Contender()
            contender.repo = self.screen.repo
            contender.screen = SyncLogin()
            with self.assertRaises(GateWaiting):
                contender.cli(_paths.tmpdir())
            self.contentions += 1
        super().wait(seconds)

    def test_update_wait_keeps_final_gate(self):
        tmp = self.scenario({})
        self.screen = SyncFailure()
        self.contentions = 0
        rc, result = self.cli(tmp)
        self.assertEqual(self.contentions, 1)
        self.assertEqual(self.screen.updates, 2)
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
        threading.Event().wait(0.3)
        contender = Contender()
        contender.repo = self.screen.repo
        contender.screen = SyncLogin()
        rc, result = contender.cli(_paths.tmpdir())
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
