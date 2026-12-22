import json
import unittest

import _paths
import lead_io
import lead_run
import test_lead_run as fixtures
from test_merge_binding import BIND, SHA, io_for, merges, view
from test_merge_conflict_queue import status, team, with_graphql


class CurrentBaseTest(unittest.TestCase):
    def test_queue_without_verified_checks_requires_current_base(self):
        required = "required_status_checks"
        for rc, rules in [
            (0, []),
            (1, "HTTP 503"),
            (0, [{"type": required}]),
            (0, [{"type": required, "parameters": {}}]),
            (0, [{"type": required, "parameters": {required: []}}]),
            (0, [{"type": required, "parameters": {required: [{"context": "full-suite"}]}}]),
        ]:
            for behind in (0, 250):
                with self.subTest(rules=rules, behind=behind):
                    io, run, enqueued = with_graphql(io_for([view(), view(state="MERGED")]),
                                                      [status(), status(state="MERGED")])
                    io.merge_guard = True
                    run.on("gh", "api", "repos/org/repo/rules/branches/agent",
                           rc=rc, out=rules if rc else json.dumps(rules))
                    run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}",
                           out=json.dumps(dict(behind_by=behind, ahead_by=41)))
                    if not behind:
                        self.assertEqual(io.merge(7, BIND)["pr"], 12)
                        self.assertEqual(len(merges(run)), 1)
                        continue
                    with self.assertRaises(lead_io.StaleBaseError) as caught:
                        io.merge(7, BIND)
                    self.assertEqual(merges(run), [])
                    self.assertEqual(enqueued, [])
                    self.assertEqual(caught.exception.base, "agent")
                    self.assertRegex(str(caught.exception), r"(?i)queue|佇列")
                    self.assertRegex(str(caught.exception), r"測試|檢查")
                    self.assertIn("同步", str(caught.exception))

    def run_merge(self, behind, queue=False):
        io, run, fixes, comments = team([view(), view(state="MERGED")],
                                        [status(queue=queue), status(state="MERGED", queue=queue)])
        io.pr_snapshot = lambda pr: dict(fixtures.SNAP, head_sha=SHA, number=pr)
        runner, _, _ = fixtures.make(_paths.tmpdir(), io=io, repo=BIND["repo"])
        io.merge_guard = runner.merge_guard
        if queue:
            checks = [{"context": "ci"}]
            rules = [{"type": "required_status_checks", "parameters": {"required_status_checks": checks}}]
            run.on("gh", "api", "repos/org/repo/rules/branches/agent", out=json.dumps(rules))
            group = dict(id=42, event="merge_group", head_branch="gh-readonly-queue/agent/pr-12-abc",
                         head_sha="c" * 40, status="completed", conclusion="success")
            run.on("gh", "api", "repos/org/repo/actions/runs?event=merge_group",
                   out=json.dumps({"workflow_runs": [group]}))
            run.on("gh", "api", "repos/org/repo/actions/runs/42/jobs",
                   out=json.dumps({"jobs": [dict(name="ci", status="completed", conclusion="success")]}))
        passed = dict(sha=SHA, context="full-suite", state="success", creator={"login": "tst"},
                      description="test --all (exit 0) tests=42")
        run.on("gh", "api", "--paginate", "--slurp", f"repos/org/repo/commits/{SHA}/statuses?per_page=100",
               out=json.dumps([[passed]]))
        comparison = dict(status="diverged" if behind else "ahead", behind_by=behind, ahead_by=1)
        run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}",
               rc=1 if behind is None else 0, out="HTTP 503" if behind is None else json.dumps(comparison))
        result = lead_run.lead.run_issue(7, io, max_failures=1)
        return lead_run.exit_code(result["status"]), merges(run), fixes, comments

    def test_clean_head_with_old_suite_must_sync_before_merge(self):
        code, merged, fixes, comments = self.run_merge(1)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(len(fixes), 1, comments)
        self.assertIn("origin/agent", fixes[0])

    def test_base_lookup_failure_blocks_merge_with_reason(self):
        code, merged, fixes, comments = self.run_merge(None)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(fixes, [])
        self.assertRegex(" ".join(comments), r"目標分支|基底|base|compare|agent")

    def test_current_head_and_queue_still_merge(self):
        for behind, queue in [(0, False), (0, True), (1, True)]:
            with self.subTest(behind=behind, queue=queue):
                code, merged, fixes, comments = self.run_merge(behind, queue)
                self.assertEqual(code, 0, comments)
                self.assertEqual(len(merged), 1)
                self.assertEqual(fixes, [])
