import subprocess
import unittest
from unittest.mock import patch

import _paths
import lead_run
import test_lead_local_decisions as local
from test_lead_run import GOOD_BUILD, ok
from test_red_by_tester_chain import WROTE, chain_drive


class LeadFirstTest(unittest.TestCase):
    def stop(self, builds=(), writer=None, handoff=False, change=None):
        case = local.LocalDecisionTest()
        case.setUp()
        case.drive = chain_drive([ok(item) for item in (*builds, GOOD_BUILD)])
        dispatch = case.dispatch

        def respond(argv):
            response = dispatch(argv)
            if change and local.val(argv, "--name") == local.BUILDER:
                case.io.body = case.io.body.replace(*change)
            return response

        case.dispatch = respond
        if writer:
            case.drive.on("test-writer", ok(WROTE), ok(WROTE), ok(writer))
        calls = []

        def launch(argv, **kwargs):
            self.assertEqual(argv[:2], ["claude", "-p"])
            self.assertEqual(len(argv), 3)
            calls.append(argv[2])
            return subprocess.CompletedProcess(argv, 1, "", "")

        with patch("subprocess.run", launch), patch.object(lead_run.Runner, "autonomous", True):
            result = case.run_format(redone=local.BAD)[0] if handoff else case.run_issue()
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        self.outcome = result
        return calls

    def test_local_stop_launches_fresh_lead_before_escalating_failed_launch(self):
        wrong = dict(GOOD_BUILD, status="tests_wrong", needs_decision="none", pr="")
        premise = [dict(wrong, blockers=[reason]) for reason in ("缺測試資料", "測試前提缺少暫存目錄")]
        conflict = dict(GOOD_BUILD, status="red_conflict", blockers=["tests/test_shared.py"], needs_decision="none")
        blocked = dict(WROTE, status="blocked_real", blockers=["紅燈衝突交接缺少檔案"],
                       red_commits=[], needs_decision="none")
        seam = dict(wrong, needs_decision="seam", blockers=["新增 Test seam，任務目標與驗收標準維持原樣"])
        for reason, args in [
            ("測試前提", dict(builds=premise)),
            ("紅燈衝突", dict(builds=[conflict], writer=blocked)),
            ("交接", dict(handoff=True)),
            ("Test seam", dict(builds=[seam])),
        ]:
            with self.subTest(reason=reason):
                calls = self.stop(**args)
                self.assertEqual(len(calls), 1, self.outcome)
                self.assertIn(reason, calls[0])
                self.assertIn("demo 可用", calls[0])

    def test_major_change_bypasses_lead_even_when_misclassified(self):
        for kind in ("permission", "acceptance", "none"):
            with self.subTest(kind=kind):
                change = ("demo 可用", "只需啟動") if kind == "none" else None
                wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=["請確認"], needs_decision=kind)
                self.assertEqual(self.stop([wrong], change=change), [])
