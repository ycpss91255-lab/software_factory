import fcntl
import json
import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_merge_stale_base import QueryScreens


class ResultScreens(QueryScreens):
    def __init__(self):
        super().__init__()
        self.failures = {}
        self.writes = []
        self.checks = None

    def run(self, argv, **kw):
        if argv[:3] == ["gh", "pr", "merge"] and self.accept_first:
            self.attempts += 1
            self.merged = True
            self.failed.append("pr merge")
            return subprocess.CompletedProcess(argv, 1, "", "network timeout")
        if argv[:3] == ["gh", "pr", "checks"] and self.checks and not self.failures.get("pr checks"):
            return subprocess.CompletedProcess(argv, 1, *self.checks)
        if argv[:3] == ["gh", "issue", "comment"] and "issue_lint_since" in kw["input"]:
            self.writes.append((len(self.waits), self.built))
        return super().run(argv, **kw)


class GithubResultTest(ApprovalCase):
    def test_forbidden_compare_with_timeout_url_escalates_without_waiting(self):
        self.screen.failures = {"compare": 1}
        self.screen.error = "HTTP 403: Forbidden (https://api.github.com/repos/o/r/compare/agent...feat/timeout)"
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.screen.waits, [])
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
        self.assertEqual(self.screen.failed, ["compare"])
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.events, [])

    def test_forbidden_compare_comment_states_reason(self):
        self.screen.failures = {"compare": 1}
        self.screen.error = "HTTP 403: Forbidden"
        rc, result = self.cli(self.tmp)
        self.assertEqual(rc, 2, result)
        self.assertRegex("\n".join(self.screen.comments), r"目標分支|基底|比較|compare")

    def test_certificate_error_with_timeout_url_escalates_without_waiting(self):
        self.screen.failures = {"compare": 1}
        self.screen.error = ('Get "https://api.github.com/repos/o/r/compare/agent...feat/timeout": '
                             "x509: certificate signed by unknown authority")
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.screen.waits, [])
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
        self.assertEqual(self.screen.failed, ["compare"])
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.events, [])

    def test_closed_network_connection_waits_then_merges(self):
        self.screen.failures = {"compare": 1}
        self.screen.error = "read tcp: use of closed network connection"
        self.completed(self.tmp)
        self.assertEqual(self.screen.failed, ["compare"])
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.final_calls, 1)

    def test_confirmed_merge_resets_budget_before_issue_lookup(self):
        self.screen.accept_first = True
        self.screen.failures = {"issue state": 61}
        self.completed(self.tmp)
        self.assertEqual(self.screen.failed, ["pr merge"] + ["issue state"] * 61)
        self.assertEqual(self.screen.waits, [60] * 62)
        self.assertEqual(self.screen.attempts, 1)
        self.assertTrue(self.screen.cleanup)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])

    def test_no_checks_resets_budget_before_merge(self):
        self.screen.checks = ("", "no checks reported on the 'feat/7-demo' branch")
        self.screen.failures = {"pr checks": 40, "pr merge": 40}
        self.completed(self.tmp)
        self.assertEqual(self.screen.failed, ["pr checks"] * 40 + ["pr merge"] * 40)
        self.assertEqual(self.screen.waits, [60] * 80)
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])

    def test_failed_network_tests_escalates_immediately(self):
        self.screen.checks = ('[{"name":"network-tests","bucket":"fail"}]', "")
        rc, result = self.cli(self.tmp)
        self.assertEqual(self.screen.waits, [])
        self.assertEqual(rc, 2, result)
        self.assertIn("ready-for-human", result["report"])
        self.assertIn("network-tests=fail", " ".join(self.screen.comments))
        self.assertEqual(self.screen.attempts, 0)
        self.assertEqual(self.screen.events, [])

    def test_timeout_branch_without_checks_merges(self):
        self.screen.checks = ("", "no checks reported on the 'feat/7-timeout' branch")
        self.completed(self.tmp)
        self.assertEqual(self.screen.waits, [])
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.events, [])

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.screen = ResultScreens()

    def wait(self, seconds):
        if seconds == 60:
            with Path(self.tmp, "box", "lead-7.lock").open() as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 80)
        super().wait(seconds)

    def exemption(self, failures):
        settings = Path(self.tmp, "p_ws", ".herdr-tracks", "settings")
        settings.mkdir(parents=True, exist_ok=True)
        (settings / "issue_lint_since.json").write_text(
            json.dumps({"key": "issue_lint_since", "value": "9"}))
        self.screen.failures = {"issue comment": failures}

    def test_exemption_delivered_before_builder(self):
        self.exemption(1)
        self.completed(self.tmp)
        self.assertEqual(self.screen.writes, [(0, False), (1, False)])
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(sum("issue_lint_since" in c for c in self.screen.comments), 1)
        self.assertTrue(self.screen.built)
        self.assertEqual(self.screen.events, [])

    def test_exemption_outage_stops_before_builder(self):
        self.exemption(1000)
        rc, result = self.cli(self.tmp)
        self.assertFalse(self.screen.built)
        self.assertEqual(rc, 3, result)
        self.assertIn("needs-coordinator", result["report"])
        self.assertEqual(self.screen.waits, [60] * 61)
        self.assertEqual(self.screen.writes[:62], [(i, False) for i in range(62)])
        self.assertEqual(self.screen.events, [])
        folder = Path(self.tmp, "box", "outbox")
        rows = [json.loads(p.read_text()) for p in sorted(folder.rglob("*.json"))]
        self.assertEqual(sum("issue_lint_since" in r["body"] for r in rows), 1)
        self.assertIn("needs-coordinator", [r["body"] for r in rows if r["action"] == "add"])
