import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_run import GOOD_BUILD, GOOD_ISSUE, ok
from test_red_by_tester_chain import chain_drive, names
from test_team_fills_sections import SEAM, TEAM


class SupplementBaselineTest(unittest.TestCase):
    def run_supplemented(self, body, summary=None, change=None):
        case = local.LocalDecisionTest()
        case.setUp()
        case.io.body = body
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["測試缺少資料"])
        case.drive = chain_drive([ok(wrong), ok(GOOD_BUILD)])
        if summary:
            case.drive.on("research", ok(dict(status="done", summary=summary, blockers=[], approvals=[])))
        dispatch = case.dispatch

        def respond(argv):
            response = dispatch(argv)
            if change and local.val(argv, "--name") == local.BUILDER:
                case.io.body = case.io.body.replace(*change)
            return response

        case.dispatch = respond
        launches = []

        def launch(argv, **kwargs):
            launches.append(argv[:2])
            return subprocess.CompletedProcess(argv, 1, "", "")

        with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True), \
                patch.object(local, "CHAIN", TEAM):
            result = case.run_issue()
        self.assertEqual(launches, [], result)
        return case, result

    def test_sections_supplied_by_the_team_are_not_a_requirement_change(self):
        for label, body, summary in (
            ("Test seams", GOOD_ISSUE.replace(SEAM + "\n", ""), SEAM),
            ("驗收標準", GOOD_ISSUE.replace("- [ ] demo 可用", "- demo 可用"), None),
        ):
            with self.subTest(section=label):
                self.assertNotEqual(body, GOOD_ISSUE)
                case, result = self.run_supplemented(body, summary)
                self.assertTrue(any(f"## {label}" in text for text in case.io.issue_comments(7)))
                case.assert_completed(result)
                self.assertEqual(len([name for name in names(case.drive) if "test-writer" in name]), 4)

    def test_requirement_change_after_a_supplement_still_escalates(self):
        case, result = self.run_supplemented(GOOD_ISSUE.replace(SEAM + "\n", ""), SEAM, ("demo 可用", "只需啟動"))
        case.assert_escalated(result)
