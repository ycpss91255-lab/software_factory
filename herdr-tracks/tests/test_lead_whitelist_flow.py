import json
import unittest
from pathlib import Path

import _paths
import policy
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive


class LeadWhitelistFlow(unittest.TestCase):
    def exercise(self, category, passed):
        io = RecordsIO()
        comments = []
        calls = []
        io.comment = lambda issue, body: comments.append((issue, body)) or "https://example.test/c/1"
        reason = "standards-r1 要求以真實路徑取代內部 mock" if category == "strengthen_tests" else "變更需求"
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[reason])
        drive = chain_drive(builder=[ok(wrong), ok(wrong), ok(GOOD_BUILD)])
        runner, _, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN, io=io)
        shell = runner.sh
        checks = policy.load().get("lead_whitelist", {}).get(category, {}).get("checks", ["replay"])
        evidence = {key: dict(command=f"verify {key}", result=f"result-{key}", passed=passed) for key in checks}

        def run(argv, timeout=None):
            if "lead_decision.py" in [Path(str(arg)).name for arg in argv]:
                calls.append(argv)
                return (0 if passed else 1), json.dumps(dict(category=category, allowed=passed, checks=evidence))
            return shell(argv, timeout=timeout)

        runner.sh = run
        result = runner.verify(7)
        records = [body for issue, body in comments if issue == 7 and "[decision:lead-" in body]
        return result, records, calls, evidence

    def test_second_report_with_verified_real_path_change_records_evidence_and_continues(self):
        result, records, calls, evidence = self.exercise("strengthen_tests", True)
        self.assertNotEqual(result.get("reason"), "coordinator_decision")
        self.assertTrue(calls)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(len(records), 1)
        self.assertRegex(records[0], r"\[decision:lead-[0-9a-f]+\]")
        self.assertIn("strengthen_tests", records[0])
        for check in evidence.values():
            self.assertIn(check["command"], records[0])
            self.assertIn(check["result"], records[0])

    def test_failed_or_unlisted_decision_still_escalates(self):
        for category, passed in (("strengthen_tests", False), ("unknown", True)):
            result, records, _, _ = self.exercise(category, passed)
            self.assertEqual(result.get("reason"), "coordinator_decision")
            self.assertEqual(records, [])
