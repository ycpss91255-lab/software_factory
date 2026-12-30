import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
import test_lead_local_premise as premise
from test_lead_restart import lead_decision
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import WROTE, chain_drive
from test_review_handoff_gate import BAD, GOOD

SEAM = dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="seam",
            blockers=["新增 Test seam，任務目標與驗收標準維持原樣"])
DECIDED = "沿用既有輸出格式"


class LeadOutcomeTest(unittest.TestCase):
    def setUp(self):
        self.prompts = []
        self.handled = lambda: None
        real = subprocess.run

        def launch(argv, *args, **kwargs):
            if argv[0] != "claude":
                return real(argv, *args, **kwargs)
            self.assertEqual(argv[:2], ["claude", "-p"])
            self.assertEqual(len(argv), 3)
            self.prompts.append(argv[2])
            self.assertLess(len(self.prompts), 5)
            self.handled()
            kind = "seam" if "needs_decision: seam" in argv[2] else "none"
            self.active.io.comment(7, lead_decision(kind, len(self.prompts)))
            return subprocess.CompletedProcess(argv, 0, "", "")

        for patcher in (patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def case(self, *builds):
        case = local.LocalDecisionTest()
        self.active = case
        case.setUp()
        case.drive = chain_drive([ok(item) for item in builds])
        return case

    def assert_continued(self, case, result):
        self.assertEqual(len(self.prompts), 1, result)
        case.assert_completed(result)

    def test_new_seam_continues_after_lead_with_latest_decision(self):
        case = self.case(SEAM, GOOD_BUILD)
        case.io.comment(7, f"決定：{DECIDED}\n類型：approve\n\n[decision:coordinator-0123456789]")
        self.assert_continued(case, case.run_issue())
        self.assertIn(DECIDED, self.prompts[0])

    def test_seam_decision_can_append_but_cannot_replace_existing_interface(self):
        original = "- 介面：介面X.py｜抓得到：A｜抓不到：B"
        added = "- 介面：介面Y.py｜抓得到：C｜抓不到：D"
        for keep in (True, False):
            with self.subTest(keep=keep):
                self.prompts.clear()
                case = self.case(SEAM, GOOD_BUILD)
                self.assertIn(original, case.io.body)

                def update_issue():
                    replacement = original + "\n" + added if keep else added
                    case.io.body = case.io.body.replace(original, replacement)

                self.handled = update_issue
                result = case.run_issue()
                self.assertEqual(len(self.prompts), 1, result)
                if keep:
                    case.assert_completed(result)
                else:
                    case.assert_escalated(result)

    def test_failed_conflict_handoff_continues_after_lead(self):
        case = self.case(dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"],
                              needs_decision="none"), GOOD_BUILD)
        case.drive.on("test-writer", ok(WROTE), ok(WROTE), ok(dict(WROTE, red_commits=[])))
        make = local.make

        def failing(*args, **kwargs):
            made = make(*args, **kwargs)
            shell = made[0].sh

            def run(argv, *rest, **options):
                if any(str(arg).endswith("merge_base.py") for arg in argv) and not self.prompts:
                    return 1, "暫存內容缺少一側的測試"
                return shell(argv, *rest, **options)

            made[0].sh = run
            return made

        with patch.object(local, "make", failing):
            result = case.run_issue()
        self.assert_continued(case, result)
        self.assertIn("暫存內容缺少一側的測試", self.prompts[0])

    def test_rejected_handoff_continues_after_lead(self):
        case = self.case(GOOD_BUILD)
        self.handled = lambda: setattr(case.io, "redone", dict(GOOD, task_hash="spec-r1"))
        self.assert_continued(case, case.run_format(redone=BAD)[0])

    def test_failed_premise_continues_only_when_assertions_are_restored(self):
        for restored in (True, False):
            with self.subTest(restored=restored):
                self.prompts.clear()
                case = premise.LocalPremiseTest()
                self.active = case
                self.addCleanup(case.doCleanups)
                self.handled = lambda: restored and case.git("reset", "-q", "--hard", "HEAD^")
                result, reason = case.by_builder(weaken=True)
                self.assertTrue(case.adjusted)
                if restored:
                    self.assertEqual(len(self.prompts), 1, result)
                    case.assert_adjusted_by_writer(result, reason, 3)
                else:
                    self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                    self.assertIn("needs-coordinator", case.io.held)
                    self.assertEqual(premise.names(case.drive).count(premise.BUILDER), 2)

    def test_reworded_same_stop_goes_to_coordinator_without_second_lead(self):
        case = self.case(SEAM, dict(SEAM, blockers=["請補一個測試介面，需求不變"]))
        result = case.run_issue()
        self.assertEqual(len(self.prompts), 1, result)
        case.assert_escalated(result)
