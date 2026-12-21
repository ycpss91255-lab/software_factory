import json
import unittest

import _paths
import lead_run
import test_lead_run as fixtures
from test_merge_binding import BIND, SHA, merges, view
from test_merge_conflict_queue import status, team


class BaseCompareEdgeTest(unittest.TestCase):
    def run_merge(self, out):
        io, run, fixes, comments = team([view(), view(state="MERGED")],
                                        [status(queue=False), status(state="MERGED", queue=False)])
        io.pr_snapshot = lambda pr: dict(fixtures.SNAP, head_sha=SHA, number=pr)
        runner, _, _ = fixtures.make(_paths.tmpdir(), io=io, repo=BIND["repo"])
        io.merge_guard = runner.merge_guard
        passed = dict(sha=SHA, context="full-suite", state="success", creator={"login": "tst"},
                      description="test --all (exit 0) tests=42")
        run.on("gh", "api", "--paginate", "--slurp", f"repos/org/repo/commits/{SHA}/statuses?per_page=100",
               out=json.dumps([[passed]]))
        run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}", out=out)
        result = lead_run.lead.run_issue(7, io, max_failures=1)
        return lead_run.exit_code(result["status"]), merges(run), fixes, comments

    def test_head_only_behind_must_sync_before_merge(self):
        out = json.dumps(dict(status="behind", behind_by=3, ahead_by=0))
        code, merged, fixes, comments = self.run_merge(out)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(len(fixes), 1, comments)

    def test_unparseable_compare_blocks_merge_with_reason(self):
        code, merged, fixes, comments = self.run_merge("<html>bad gateway</html>")
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(fixes, [])
        self.assertRegex(" ".join(comments), r"目標分支|基底|base|compare|agent")

    def test_compare_without_behind_count_blocks_merge(self):
        out = json.dumps(dict(status="ahead", ahead_by=1))
        code, merged, fixes, comments = self.run_merge(out)
        self.assertEqual(merged, [])
        self.assertNotEqual(code, 0)
        self.assertEqual(fixes, [])
