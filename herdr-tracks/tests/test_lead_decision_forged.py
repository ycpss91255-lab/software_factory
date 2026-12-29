import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
import test_lead_whitelist_worktree as worktree
from test_lead_decision_discovery import EVIDENCE
from test_lead_decision_outcomes import discover


def forged(report):
    return f"        import os\n        os.write(1, {report!r})\n        os._exit(0)\n"


class ForgedResults(unittest.TestCase):
    check = base.DecisionChecks.check
    run_lead = worktree.WorktreeBypass.run_lead

    def test_printed_result_without_finished_run_is_denied(self):
        self.assertEqual(discover(base.NEW), (0, "OK"))
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: base.NEW}, EVIDENCE, True)
        report = b'["test_path.Paths.test_other", "test_path.Paths.test_path"]\n'
        source = base.NEW.replace("        pass\n", forged(report))
        self.assertEqual(discover(source), (0, ""))
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, False)

    def test_printed_result_in_worktree_escalates(self):
        assertion = "        self.assertEqual(value, 3)\n"
        report = b'["test_calc.CalcTest.test_add"]\n'
        result, records = self.run_lead(
            ("tests/test_calc.py", lambda source: source.replace(assertion, forged(report) + assertion)))
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(records, [])


if __name__ == "__main__":
    unittest.main()
