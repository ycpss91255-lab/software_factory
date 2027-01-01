import unittest

import test_lead_local_premise as premise
from test_lead_run import finding, ok
from test_red_by_tester_chain import names, val
from test_review_writer_rounds import problem


class InputReview(unittest.TestCase):
    def test_fresh_tester_verdict_controls_builder_and_is_recorded(self):
        for passed in (True, False):
            with self.subTest(passed=passed):
                self.exercise(passed)

    def exercise(self, passed):
        flow = premise.LocalPremiseTest()
        self.addCleanup(flow.doCleanups)
        original = flow.dispatch
        reason = "更正輸入後漏掉原本的邊界條件"
        reviewers = []

        def dispatch(argv):
            name = val(argv, "--name")
            if flow.due() and "test-writer" in name and not flow.adjusted:
                flow.adjusted = True
                path = flow.root / "tests/test_calc.py"
                source = path.read_text()
                self.assertIn("calc.add(1, 2)", source)
                path.write_text(source.replace("calc.add(1, 2)", "calc.add(2, 1)"))
                flow.git("commit", "-q", "-am", premise.PREMISE)
                flow.premise = flow.git("rev-parse", "HEAD")
            if flow.adjusted and flow.due() and "tester" in name:
                self.assertEqual(val(argv, "--role"), "tester")
                self.assertNotIn(name, names(flow.drive))
                reviewers.append(name)
                problems = [] if passed else [problem(reason, needs_decision="none")]
                flow.drive.on("tester", ok(finding("tester", problems)), ok(finding("tester")))
            return original(argv)

        flow.dispatch = dispatch
        result, _ = flow.by_builder()
        order = names(flow.drive)
        self.assertTrue(flow.adjusted)
        self.assertTrue(reviewers, order)
        self.assertEqual(order.count(premise.BUILDER), 3 if passed else 2, result)
        records = flow.io.issue_comments(7)
        if passed:
            self.assertEqual(premise.lead_run.exit_code(result["status"]), 0, result)
            self.assertNotIn("needs-coordinator", flow.io.held)
            verdicts = [body for body in records if flow.premise[:7] in body]
            self.assertRegex("\n".join(verdicts), "通過|同意|確認無誤")
        else:
            self.assertIn(reason, "\n".join(records))
