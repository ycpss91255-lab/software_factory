import unittest

import _paths
import lead_run
from test_lead_run import finding


RUN = {"command": f"python3 -I /w/.herdr-tracks/app/tools/probe.py --worktree /w/worktree/1/x --head {'a' * 40} --timeout 2",
       "exit_code": 1, "output": "FAILED (failures=1)"}


class ProbeRuns(unittest.TestCase):
    def outcome(self, **fields):
        check = {"id": "probe", "pass": True, "reason": "已核對", "needs_decision": "none", **fields}
        return lead_run.review_outcome([finding("spec"), finding("standards"), finding("tester", checks=[check])])

    def test_probe_exit_two_can_be_a_test_result(self):
        result = self.outcome(probes=[dict(RUN, exit_code=2)])
        self.assertTrue(result["ok"], result["feedback"])

    def test_minor_failed_probe_blocks_acceptance(self):
        result = self.outcome(**{"pass": False, "severity": "minor", "probes": [RUN]})
        self.assertFalse(result["ok"])

    def test_incomplete_probe_blocks_acceptance(self):
        for code, output in ((124, "timeout"), (125, "not run")):
            with self.subTest(exit_code=code):
                result = self.outcome(probes=[dict(RUN, exit_code=code, output=output)])
                self.assertFalse(result["ok"], "反例未完成卻通過驗收")

    def test_claim_without_probe_run_is_rejected(self):
        for code in (0, 1):
            with self.subTest(exit_code=code):
                result = self.outcome(probes=[dict(RUN, exit_code=code)])
                self.assertTrue(result["ok"], result["feedback"])
        for name, fields in (("missing", {}), ("empty", {"probes": []}),
                             ("other command", {"probes": [dict(RUN, command="git diff HEAD^ HEAD")]}),
                             ("no exit code", {"probes": [dict(RUN, exit_code=None)]}),
                             ("no output", {"probes": [dict(RUN, output="")]})):
            with self.subTest(case=name):
                self.assertFalse(self.outcome(**fields)["ok"], "沒有反例執行結果卻通過驗收")
