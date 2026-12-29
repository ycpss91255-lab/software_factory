import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base
from test_lead_decision_discovery import EVIDENCE, execute


class LocalImports(unittest.TestCase):
    check = base.DecisionChecks.check

    def verify(self, header, assertion, added, allowed):
        before = header + base.OLD.replace("        pass\n", f"        {assertion}\n")
        after = before.replace(f"        {assertion}\n", added + f"        {assertion}\n")
        for source in (before, after):
            self.assertTrue(execute(source).wasSuccessful())
        self.check("strengthen_tests", {base.FILE: before}, {base.FILE: after}, EVIDENCE, allowed)

    def test_local_import_keeps_the_source_of_names_in_use(self):
        pick = "from math import floor as pick\n", "self.assertGreater(pick(1.5), 0)"
        self.verify(*pick, "        import json\n", True)
        for case, header, assertion, added in (
            ("module_alias", "import posixpath as paths\n", "self.assertEqual(paths.basename('a'), 'a')",
             "        import ntpath as paths\n"),
            ("builtin", "", "self.assertGreater(round(1.4), 0)", "        from math import ceil as round\n"),
            ("global", *pick, "        global pick\n        from math import ceil as pick\n"),
        ):
            with self.subTest(case=case):
                self.verify(header, assertion, added, False)


if __name__ == "__main__":
    unittest.main()
