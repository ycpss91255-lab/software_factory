import fcntl
import json
import subprocess
import unittest
from pathlib import Path

import _paths
import lead_run
import test_lead_run as fixtures
from test_approve_in_process import ApprovalCase
from test_lead_merge_wait import MergeScreens
from test_merge_binding import BIND, SHA, merges, view
from test_merge_conflict_queue import status, team


class CurrentBaseTest(unittest.TestCase):
    def run_merge(self, behind, queue=False):
        io, run, fixes, comments = team([view(), view(state="MERGED")],
                                        [status(queue=queue), status(state="MERGED", queue=queue)])
        io.pr_snapshot = lambda pr: dict(fixtures.SNAP, head_sha=SHA, number=pr)
        runner, _, _ = fixtures.make(_paths.tmpdir(), io=io, repo=BIND["repo"])
        io.merge_guard = runner.merge_guard
        passed = dict(sha=SHA, context="full-suite", state="success", creator={"login": "tst"},
                      description="test --all (exit 0) tests=42")
        run.on("gh", "api", "--paginate", "--slurp", f"repos/org/repo/commits/{SHA}/statuses?per_page=100",
               out=json.dumps([[passed]]))
        comparison = dict(status="diverged" if behind else "ahead", behind_by=behind, ahead_by=1)
        run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}",
               rc=1 if behind is None else 0, out="HTTP 403" if behind is None else json.dumps(comparison))
        result = lead_run.lead.run_issue(7, io, max_failures=1)
        return lead_run.exit_code(result["status"]), merges(run), fixes, comments

    def test_clean_head_with_old_suite_must_sync_before_merge(self):
        code, merged, fixes, comments = self.run_merge(1)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(len(fixes), 1, comments)
        self.assertIn("origin/agent", fixes[0])

    def test_forbidden_lookup_blocks_merge_with_reason(self):
        code, merged, fixes, comments = self.run_merge(None)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(fixes, [])
        self.assertRegex(" ".join(comments), r"目標分支|基底|base|compare|agent")

    def test_current_head_and_queue_still_merge(self):
        for behind, queue in [(0, False), (0, True)]:
            with self.subTest(behind=behind, queue=queue):
                code, merged, fixes, comments = self.run_merge(behind, queue)
                self.assertEqual(code, 0, comments)
                self.assertEqual(len(merged), 1)
                self.assertEqual(fixes, [])


class QueryScreens(MergeScreens):
    def __init__(self):
        super().__init__()
        self.failures = {"compare": 62}
        self.failed = []
        self.error = "HTTP 503"
        self.tasks = {}
        self.final_calls = 0

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        task = Path(argv[argv.index("--task-file") + 1]).read_bytes()
        if name.endswith("-review-final"):
            self.final_calls += 1
        if not self.failed:
            self.tasks[name] = task
        elif self.failed[0] not in ("compare", "suite") or (
                not name.endswith("-review-final") and self.tasks.get(name) != task):
            self.repeated.append(name)
        return super().drive(argv)

    def run(self, argv, **kw):
        if argv[0] == "gh":
            op = " ".join(argv[1:3])
            if op == "pr view" and self.reviewed:
                op = "reviewed pr"
            if "--slurp" in argv and any("/statuses" in arg for arg in argv):
                op = "suite"
            if self.merged and op == "issue view" and argv[-1] == "state":
                op = "issue state"
            if argv[1] == "api" and "/compare/" in argv[2]:
                op = "compare"
            if self.failures.get(op, 0):
                self.failures[op] -= 1
                self.failed.append(op)
                error = "network timeout" if op == "pr merge" else self.error
                return subprocess.CompletedProcess(argv, 1, "", error)
            if op == "pr merge":
                self.attempts += 1
                self.merged = True
                return subprocess.CompletedProcess(argv, 0, "", "")
        return super().run(argv, **kw)


class QueryRetryTest(ApprovalCase):
    def test_exemption_lookup_recovers(self):
        settings = Path(self.tmp, "p_ws", ".herdr-tracks", "settings")
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "issue_lint_since.json").write_text(
            json.dumps({"key": "issue_lint_since", "value": "9"}))
        self.screen.failures = {"issue view": 1}
        self.completed(self.tmp)
        self.assertEqual(self.screen.failed, ["issue view"])
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.events, [])
        self.assertEqual(sum("issue_lint_since" in c for c in self.screen.comments), 1)
        self.assertEqual(self.screen.attempts, 1)
        self.assertTrue(self.screen.cleanup)

    def test_recovered_pr_query_resets_merge_budget(self):
        for query in ("reviewed pr", "pr checks"):
            with self.subTest(query=query):
                self.tmp = _paths.tmpdir()
                self.screen = QueryScreens()
                self.recovered({query: 40, "pr merge": 40})

    def test_suite_status_recovers(self):
        self.recovered({"suite": 1})

    def test_issue_state_recovers_after_merge(self):
        self.recovered({"issue state": 1})

    def recovered(self, failures):
        self.screen.failures = failures.copy()
        self.completed(self.tmp)
        expected = [op for op, count in failures.items() for _ in range(count)]
        self.assertEqual(self.screen.failed, expected)
        self.assertEqual(self.screen.waits, [60] * len(expected))
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.final_calls, 1)
        self.assertEqual(self.screen.attempts, 1)
        self.assertTrue(self.screen.cleanup)

    def test_compare_recovers(self):
        self.recovered({"compare": 1})

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.screen = QueryScreens()

    def wait(self, seconds):
        if self.screen.failed and seconds == 60:
            with Path(self.tmp, "box", "lead-7.lock").open() as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.screen.waits.append(seconds)
        super().wait(seconds)

    def test_base_lookup_failure_blocks_merge_with_reason(self):
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.final_calls, 0)
        self.assertIn("needs-coordinator", result["report"])
        self.assertEqual(rc, 3, result)
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(self.screen.failed, ["compare"] * 62)
        self.assertEqual(self.screen.events, [])
        self.assertRegex(" ".join(self.screen.comments), r"目標分支|基底|base|compare|agent")
