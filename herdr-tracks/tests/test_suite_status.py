import unittest

import test_gates as fixtures
import pr_gates
from test_suite_verifier_gate import record


def success(creator):
    return {"sha": fixtures.G, "context": "full-suite", "state": "success",
            "creator": {"login": creator}, "description": "test --all (exit 0) tests=4250"}


def verdict(statuses, *, ci=False, comments=None, checks=None):
    config = dict(require_full_suite=True, tester_account="acc", final_reviewer_account="fin",
                  trusted_authors=["acc", "fin", "builder"])
    if ci:
        config["full_suite_ci_check"] = "full-suite"
    snapshot = fixtures.pr(comments=comments or [])
    snapshot.update(head_sha=fixtures.G, number=12, statuses=statuses, check_runs=checks or [])
    return pr_gates.exit_code(pr_gates.evaluate(snapshot, config))


class SuiteStatusTest(unittest.TestCase):
    def test_only_current_final_verifier_status_proves_full_suite(self):
        passed = success("fin")
        for case, statuses in {
            "missing": [],
            "old_head": [dict(passed, sha=fixtures.R)],
            "other_context": [dict(passed, context="changed-only")],
            "builder": [success("builder")],
            "acceptance": [success("acc")],
            "pending": [dict(passed, state="pending")],
            "failure": [dict(passed, state="failure")],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(statuses, comments=[record()]), 1)
        self.assertEqual(verdict([passed]), 0)

    def test_ci_requires_full_suite_commit_status_on_current_head(self):
        passed = success("github-actions[bot]")
        check = {"name": "full-suite", "head_sha": fixtures.G,
                 "status": "completed", "conclusion": "success"}
        for case, statuses in {
            "check_run_only": [],
            "old_head": [dict(passed, sha=fixtures.R)],
            "other_context": [dict(passed, context="changed-only")],
            "pending": [dict(passed, state="pending")],
            "failure": [dict(passed, state="failure")],
        }.items():
            with self.subTest(case=case):
                self.assertEqual(verdict(statuses, ci=True, checks=[check]), 1)
        self.assertEqual(verdict([passed], ci=True), 0)
