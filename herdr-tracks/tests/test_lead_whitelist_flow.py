import json
import subprocess
import unittest
from pathlib import Path

import _paths
from test_accept_replay import DISCOVER, ReplayRepo, TEST_CALC, red_message
from test_lead_run import GOOD_BUILD, make, ok
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive


CHECKS = ["scope", "gates", "reversible", "external_writes", "tests_only", "test_count",
          "assertions", "skip", "red_names", "replay"]


def real_change(case, runner, scenario):
    repo = ReplayRepo(case)
    wt = runner.wt_path
    Path(wt).parent.mkdir(parents=True, exist_ok=True)
    repo.git("worktree", "move", repo.wt, wt)
    repo.wt = wt
    repo.git("branch", "-m", "feat/7-demo", cwd=wt)
    repo.git("update-ref", "refs/remotes/origin/agent", "base")
    path = "tests/test_calc.py"
    source = TEST_CALC.format(a=1, b=2, want=3)
    mock = "        from unittest.mock import Mock\n        value = Mock(return_value=3)()\n"
    assertion = "        self.assertEqual(value, 3)\n"
    repo.write(path, source + mock + assertion, wt)
    message = red_message(DISCOVER, "FAIL: test_add")
    red = repo.commit(message, wt)
    prior = repo.green(red)
    repo.git("update-ref", "refs/remotes/origin/feat/7-demo", prior)
    value = "calc.add(2, 2)" if scenario == "failing" else "calc.add(2, 1)"
    repo.write(path, source + f"        value = {value}\n" + assertion, wt)
    premise = "test(calc): premise — 改用實際加法（#1）\n\n原因：移除 mock。"
    repo.commit(message if scenario == "unpaired" else premise, wt)
    if scenario == "dirty":
        repo.write("extra", "dirty", wt)
    if scenario == "branch":
        repo.git("switch", "-c", "other", cwd=wt)
    shell = runner.sh
    reports = []

    def run(argv, timeout=None):
        if "--category" not in argv:
            return shell(argv, timeout=timeout)
        process = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
        reports.append(json.loads(process.stdout))
        return process.returncode, process.stdout

    runner.sh = run
    return reports


class LeadWhitelistFlow(unittest.TestCase):
    def exercise(self, category, passed):
        io = RecordsIO()
        comments = []
        calls = []
        io.comment = lambda issue, body: comments.append((issue, body)) or "https://example.test/c/1"
        reason = "standards-r1 要求以真實路徑取代內部 mock" if category == "strengthen_tests" else "變更需求"
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[reason],
                     needs_decision="none" if category == "strengthen_tests" else "scope")
        first = dict(wrong, blockers=["測試前提缺少暫存目錄"])
        drive = chain_drive(builder=[ok(first), ok(wrong), ok(dict(GOOD_BUILD, needs_decision="none"))])
        runner, _, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN, io=io)
        shell = runner.sh
        checks = CHECKS
        evidence = {key: dict(command=f"verify {key}", result=f"result-{key}", passed=passed) for key in checks}

        def run(argv, timeout=None):
            if "lead_decision.py" in [Path(str(arg)).name for arg in argv]:
                calls.append(argv)
                return (0 if passed else 1), json.dumps(dict(category=category, allowed=passed, checks=evidence))
            return shell(argv, timeout=timeout)

        if category == "strengthen_tests" and passed:
            calls = real_change(self, runner, "valid")
        else:
            runner.sh = run
        result = runner.verify(7)
        if category == "strengthen_tests" and passed:
            self.assertEqual(len(calls), 1)
            evidence = calls[0]["checks"]
            self.assertEqual(set(evidence), set(CHECKS))
            self.assertIn("accept.py --replay", evidence["replay"]["command"])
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
            result, records, calls, _ = self.exercise(category, passed)
            self.assertEqual(result.get("reason"), "coordinator_decision")
            self.assertEqual(bool(calls), category == "strengthen_tests")
            self.assertEqual([body for body in records if "strengthen_tests" in body], [])
