import unittest

import test_lead_local_premise as premise
from test_red_by_tester_chain import names, val


class InputRecord(unittest.TestCase):
    def adjusted(self, old, new):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        original = flow.dispatch
        reviewers = []

        def dispatch(argv):
            name = val(argv, "--name")
            if flow.due() and "test-writer" in name and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                source = path.read_text()
                self.assertEqual(source.count(old), 1)
                path.write_text(source.replace(old, new))
                flow.git("commit", "-q", "-am", premise.PREMISE)
                flow.premise = flow.git("rev-parse", "HEAD")
            answer = original(argv)
            if flow.adjusted and flow.due() and "tester" in name:
                reviewers.append(name)
            return answer

        flow.dispatch = dispatch
        flow.by_builder()
        self.assertTrue(flow.adjusted)
        return flow, reviewers

    def test_only_input_changes_reach_tester_and_its_verdict_is_recorded(self):
        with self.subTest(change="expected"):
            flow, reviewers = self.adjusted("calc.add(1, 2), 3", "calc.add(2, 2), 4")
            self.assertEqual(reviewers, [])
            self.assertEqual(names(flow.drive).count(premise.BUILDER), 2)
            self.assertIn("needs-coordinator", flow.io.held)
        with self.subTest(change="input"):
            flow, reviewers = self.adjusted("calc.add(1, 2)", "calc.add(2, 1)")
            self.assertEqual(len(reviewers), 1, names(flow.drive))
            commit = flow.premise[:7]
            self.assertIn(commit, flow.drive.tasks[reviewers[0]][0])
            self.assertTrue([body for body in flow.io.issue_comments(7)
                             if commit in body and "tester" in body and "核對" in body])


if __name__ == "__main__":
    unittest.main()
