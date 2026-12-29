import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
import test_lead_whitelist_worktree as worktree
from test_lead_decision_discovery import EVIDENCE, execute

HEADER = "class Paths(unittest.TestCase):\n"
SUITE = base.OLD.replace(HEADER, """LIMIT = 1

def expected():
    return 'a'

""" + HEADER + """    size = 1

    def setUp(self):
        self.want = 'a'

    def helper(self):
        return 'a'

""").replace("    def test_other", "    @unittest.skipIf(False, 'x')\n    def test_other")
STRONGER = SUITE.replace("Mock(return_value='a')()", "Path('a').name")
IMPORT = "from pathlib import Path\n"


class AllowedEdits(unittest.TestCase):
    check = base.DecisionChecks.check
    run_lead = worktree.WorktreeBypass.run_lead

    def verify(self, source, allowed, count=2, **files):
        result = execute(source)
        self.assertTrue(result.wasSuccessful())
        self.assertEqual((result.testsRun, result.skipped, result.expectedFailures), (count, [], []))
        after = {base.FILE: source} | {f"tests/{name}.py": data for name, data in files.items()}
        self.check("strengthen_tests", {base.FILE: SUITE}, after, EVIDENCE | {"scope": list(after)}, allowed)

    def test_local_import_cannot_shadow_existing_name(self):
        before = "from math import floor as pick\n" + SUITE.replace(
            "        pass\n", "        self.assertGreater(pick(1.5), 0)\n")
        after = before.replace("        self.assertGreater", "        from math import ceil as pick\n        self.assertGreater")
        for source in (before, after):
            self.assertTrue(execute(source).wasSuccessful())
        self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, False)

    def test_only_listed_edits_are_allowed(self):
        self.verify(STRONGER, True)
        self.verify(STRONGER.replace(IMPORT, IMPORT + "import json\n"), True)
        self.verify(STRONGER + "\n    def test_more(self):\n        self.assertEqual(1, 1)\n", True, count=3)
        self.verify(STRONGER, True, test_new=base.NEW)
        for case, old, new in (
            ("module_value", "LIMIT = 1", "LIMIT = 2"),
            ("module_statement", "LIMIT = 1\n", "LIMIT = 1\nprint(end='')\n"),
            ("module_helper", "def expected():\n    return 'a'", "def expected():\n    return 'b'"),
            ("class_value", "    size = 1", "    size = 2"),
            ("class_override", "    size = 1\n", "    size = 1\n    assertEqual = lambda *args: None\n"),
            ("setup", "self.want = 'a'", "self.want = 'b'"),
            ("class_helper", "def helper(self):\n        return 'a'", "def helper(self):\n        return 'b'"),
            ("import_source", IMPORT, IMPORT + "from pathlib import PurePath as Path\n"),
            ("signature", "def test_path(self)", "def test_path(self, extra=None)"),
            ("decorator", "    @unittest.skipIf(False, 'x')\n", ""),
        ):
            with self.subTest(case=case):
                self.assertEqual(STRONGER.count(old), 1)
                self.verify(STRONGER.replace(old, new), False)

    def test_neutralized_assertion_in_worktree_escalates(self):
        override = "\nCalcTest.assertEqual = lambda *args: None\n"
        result, records = self.run_lead(("tests/test_calc.py", lambda source: source + override))
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(records, [])


if __name__ == "__main__":
    unittest.main()
