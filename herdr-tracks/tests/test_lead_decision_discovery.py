import types
import unittest

import _paths  # noqa: F401
import test_lead_decision_checks as base

EVIDENCE = dict(scope=[base.FILE], reversible=True, external_writes=[],
                red_names=["test_path"], replay={"red": ["test_path"], "green": True})


def execute(source):
    module = types.ModuleType("sample")
    exec(source, module.__dict__)
    result = unittest.TestResult()
    unittest.TestLoader().loadTestsFromModule(module).run(result)
    return result


class DiscoveryLoss(unittest.TestCase):
    check = base.DecisionChecks.check

    def verify(self, source, allowed):
        self.check("strengthen_tests", {base.FILE: base.OLD}, {base.FILE: source}, EVIDENCE, allowed)

    def test_tests_the_loader_no_longer_runs_are_missing(self):
        self.assertEqual(execute(base.NEW).testsRun, 2)
        self.verify(base.NEW, True)
        for case, source in (
            ("base", base.NEW.replace("class Paths(unittest.TestCase)", "class Paths")),
            ("deleted", base.NEW + "\n    del test_other\n"),
            ("rebound", base.NEW + "\n    test_other = None\n"),
            ("load_tests", base.NEW + "\ndef load_tests(loader, tests, pattern):\n    return unittest.TestSuite()\n"),
        ):
            with self.subTest(case=case):
                self.assertLess(execute(source).testsRun, 2)
                self.verify(source, False)


if __name__ == "__main__":
    unittest.main()
