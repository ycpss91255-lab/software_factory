import unittest

import _paths
import lead_run
from test_stale_verdict import RUNNING
from test_lead_run import GOOD_BUILD, SNAP, FakeIO, finding, make, ok
from test_red_by_tester_chain import chain_drive, names
from test_two_stage_review import FINAL_PASS, TWO


BUILD = "i7-codex-builder"
WRONG = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["缺少回歸案例"]))
DONE = ok(GOOD_BUILD)
SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


def writers(first):
    return [f"i7-codex-test-writer-r{first}", f"i7-claude-test-writer-r{first + 1}"]


def problem(issue, **fields):
    return dict(file="x.py", issue=issue, fix="補上案例", severity="major",
                repro=dict(command="python3 -I x.py", output="AssertionError", sha=SHA[:7]), **fields)


class Flow:
    def __init__(self, builds, reviews=(), finals=()):
        self.drive = chain_drive(builder=builds)
        self.drive.on("review-spec", *[ok(finding("spec", items)) for items in reviews], ok(finding("spec")))
        self.drive.on("review-final", *[ok(x) for x in finals], ok(FINAL_PASS))
        commit = dict(sha=SHA, subject="docs(x): 說明（#7）", body="", author_email="bld@users.noreply.github.com",
                      files=[dict(path="docs/a.md", additions=1, deletions=0)])
        self.io = FakeIO(snap=dict(SNAP, commits=[commit]))
        self.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=self.head, head_ref="feat/7-demo")
        self.io.pr_state = lambda issue: dict(number=12, state="OPEN", headRefName="feat/7-demo", headRefOid=self.head)
        self.io.issue_comments = lambda issue: []
        self.tmp = _paths.tmpdir()
        self.head = "a" * 40
        self.start()

    def start(self):
        self.runner, _, _ = make(self.tmp, drive=self.drive, resolved=TWO, io=self.io,
                                 patch_id_fn=lambda: "p-" + self.head[:4])
        self.runner.bind(self.io)

    def rerun(self):
        self.start()
        return self.runner.resume_state(7)

    def fix(self, result, head):
        begin = len(names(self.drive))
        self.head = head * 40
        self.runner.fix(7, result["feedback"])
        return names(self.drive)[begin:]


class ReviewWriterRoundsTest(unittest.TestCase):
    def returned(self, flow, text="漏報"):
        result = flow.runner.verify(7)
        self.assertEqual(result.get("review"), "return", result)
        self.assertIn(text, result["feedback"])
        return result

    def assert_passed(self, flow):
        result = flow.runner.verify(7)
        self.assertEqual(result.get("review"), "pass", result)

    def test_each_review_return_restarts_the_count(self):
        flow = Flow([DONE, WRONG, DONE, WRONG, DONE], [[problem("漏報")], [problem("誤報")]])
        order = flow.fix(self.returned(flow), "b")
        self.assertEqual(order, [BUILD, *writers(3), BUILD])
        order = flow.fix(self.returned(flow, "誤報"), "c")
        self.assertEqual(order, [BUILD, *writers(5), BUILD])
        self.assert_passed(flow)

    def test_rerun_before_the_first_report_keeps_the_restarted_count(self):
        flow = Flow([WRONG, DONE, RUNNING, WRONG, DONE], [[problem("漏報")]])
        result = self.returned(flow)
        begin = len(names(flow.drive))
        with self.assertRaises(lead_run.Waiting):
            flow.fix(result, "b")
        self.assertEqual(flow.rerun(), {"stage": "verify"})
        self.assert_passed(flow)
        order = [n for n in names(flow.drive)[begin:] if n == BUILD or "test-writer" in n]
        self.assertEqual(order, [BUILD, BUILD, *writers(5), BUILD])

    def assert_writers_get_findings(self, reviews=(), finals=()):
        flow = Flow([WRONG, DONE, DONE], reviews, finals)
        order = flow.fix(self.returned(flow), "b")
        self.assertEqual(order, [*writers(5), BUILD])
        self.assertIn("漏報", flow.drive.tasks[writers(5)[0]][0])
        self.assertIn("漏報", flow.drive.tasks[BUILD][-1])
        self.assert_passed(flow)

    def test_assigned_review_sends_findings_to_new_writers(self):
        self.assert_writers_get_findings([[problem("漏報", role="test_writer")]])

    def test_assigned_final_sends_fixes_to_new_writers(self):
        self.assert_writers_get_findings(finals=[dict(verdict="fixes", summary="缺案例", fixes=["漏報"], role="test_writer")])

    def test_one_assigned_finding_among_others_goes_to_writers_first(self):
        self.assert_writers_get_findings([[problem("誤報"), problem("漏報", role="test_writer")]])

    def test_non_blocking_finding_does_not_assign_writers(self):
        for change in (dict(severity="minor"), dict(repro={})):
            with self.subTest(**change):
                extra = dict(problem("命名", role="test_writer"), **change)
                flow = Flow([DONE], [[problem("漏報"), extra]])
                self.assertEqual(flow.fix(self.returned(flow), "b"), [BUILD])
                self.assert_passed(flow)

    def test_first_report_after_assigned_writers_escalates(self):
        denied = ok(dict(WRONG[1]["result"], needs_decision="permission"))
        flow = Flow([DONE, denied, DONE], [[problem("漏報", role="test_writer")]])
        self.assertEqual(flow.fix(self.returned(flow), "b"), [*writers(3), BUILD])
        self.assertEqual(flow.runner.verify(7).get("reason"), "coordinator_decision")

    def test_rerun_resumes_assigned_writers_without_starting_another_cycle(self):
        flow = Flow([DONE], [[problem("漏報", role="test_writer")]])
        result = self.returned(flow)
        wrote = flow.drive.script["test-writer"][-1]
        flow.drive.on("test-writer", RUNNING, wrote)
        begin = len(names(flow.drive))
        with self.assertRaises(lead_run.Waiting):
            flow.fix(result, "b")
        self.assertEqual(flow.rerun(), {"stage": "verify"})
        self.assert_passed(flow)
        order = [n for n in names(flow.drive)[begin:] if n == BUILD or "test-writer" in n]
        self.assertEqual(order, [writers(3)[0], *writers(3), BUILD])

    def test_assignment_from_an_older_head_does_not_carry_over(self):
        flow = Flow([DONE], [[problem("漏報", role="test_writer")], [problem("誤報")]])
        self.assertEqual(flow.fix(self.returned(flow), "b"), [*writers(3), BUILD])
        self.assertEqual(flow.fix(self.returned(flow, "誤報"), "c"), [BUILD])
        self.assert_passed(flow)


if __name__ == "__main__":
    unittest.main()
