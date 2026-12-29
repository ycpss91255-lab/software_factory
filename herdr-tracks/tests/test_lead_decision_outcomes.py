import subprocess
import sys
import unittest
from pathlib import Path

import _paths
import test_lead_decision_checks as base
import test_lead_whitelist_worktree as worktree
from test_lead_decision_discovery import EVIDENCE


def discover(source):
    root = Path(_paths.tmpdir())
    (root / "test_path.py").write_text(source, encoding="utf-8")
    done = subprocess.run([sys.executable, "-I", "-m", "unittest", "discover", "-s", str(root), "-p", "test_path.py"],
                          capture_output=True, text=True, timeout=60)
    return done.returncode, (done.stderr.splitlines() or [""])[-1]


class Outcomes(unittest.TestCase):
    check = base.DecisionChecks.check
    run_lead = worktree.WorktreeBypass.run_lead

    def test_method_edits_must_keep_original_tests_passing(self):
        self.assertEqual(discover(base.NEW), (0, "OK"))
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: base.NEW}, EVIDENCE, True)
        flag = "        type(self).test_path.__unittest_expecting_failure__ = True"
        for case, source, outcome in (
            ("failure", base.NEW.replace("        pass", "        self.assertEqual(1, 2)"), (1, "FAILED (failures=1)")),
            ("expected_failure", base.NEW.replace("        pass", flag).replace("Path('a')", "Path('b')"),
             (0, "OK (expected failures=1)")),
            ("no_result", base.NEW.replace("        pass", "        __import__('os')._exit(0)"), (0, "")),
        ):
            with self.subTest(case=case):
                self.assertEqual(discover(source), outcome)
                self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, False)

    def test_skip_inside_method_in_worktree_escalates(self):
        assertion = "        self.assertEqual(value, 3)\n"
        skip = "        getattr(self, 'skipTest')('x')\n"
        result, records = self.run_lead(("tests/test_calc.py", lambda source: source.replace(assertion, skip + assertion)))
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(records, [])


if __name__ == "__main__":
    unittest.main()
