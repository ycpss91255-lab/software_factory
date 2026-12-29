import unittest

import _paths
import lead_run
from test_stale_verdict import RUNNING
from test_lead_run import GOOD_BUILD, SNAP, FakeIO, finding, make, ok
from test_red_by_tester_chain import chain_drive, names
from test_two_stage_review import TWO


BUILD = "i7-codex-builder"
WRONG = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["缺少回歸案例"]))
DENIED = ok(dict(WRONG[1]["result"], needs_decision="permission"))
DONE = ok(GOOD_BUILD)
SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"


class ReviewWriterDispatchTest(unittest.TestCase):
    def returned(self, builds, resume=False, final=False, refresh=False, **fields):
        drive = chain_drive(builder=builds)
        item = dict(file="x.py", issue="漏報", fix="由寫測試的 tester 先處理", severity="major",
                    repro=dict(command="python3 -I x.py", output="AssertionError", sha=SHA[:7]), **fields)
        drive.on("review-spec", ok(finding("spec", [item])), ok(finding("spec")))
        drive.on("review-final", ok(dict(verdict="pass", summary="通過", fixes=[])))
        if final:
            drive.on("review-spec", ok(finding("spec")))
            drive.on("review-final", ok(dict(verdict="fixes", summary="漏報", fixes=["補漏報案例"], **fields)),
                     ok(dict(verdict="pass", summary="通過", fixes=[])))
        snap = dict(SNAP, commits=[dict(sha=SHA, subject="docs(x): 說明（#7）", body="",
                                        author_email="bld@users.noreply.github.com",
                                        files=[dict(path="docs/a.md", additions=1, deletions=0)])])
        tmp = _paths.tmpdir()
        io = FakeIO(snap=snap)
        runner, _, _ = make(tmp, drive=drive, resolved=TWO, io=io)
        review = runner.verify(7)
        self.assertEqual(review.get("review"), "return", review)
        self.assertIn("漏報", review["feedback"])
        if refresh:
            drive.on("review-spec", ok(finding("spec", [dict(item, role="builder", issue="新問題")])),
                     ok(finding("spec")))
            review = runner.verify(7)
            self.assertEqual(review.get("review"), "return", review)
            self.assertIn("新問題", review["feedback"])
        start = len(names(drive))
        if resume:
            with self.assertRaises(lead_run.Waiting):
                runner.fix(7, review["feedback"])
            io.pr_state = lambda issue: dict(number=12, state="OPEN", headRefName=runner.branch, headRefOid=SHA)
            io.issue_comments = lambda issue: []
            runner, _, _ = make(tmp, drive=drive, resolved=TWO, io=io)
            runner.bind(io)
            self.assertEqual(runner.resume_state(7), {"stage": "verify"})
            result = runner.verify(7)
            return names(drive)[start:], result
        runner.fix(7, review["feedback"])
        return names(drive)[start:], runner.verify(7)

    def test_stale_headless_review_cannot_assign_next_fix(self):
        order, result = self.returned([WRONG, DONE, WRONG, DONE], role="test_writer", refresh=True)
        self.assertEqual(order, [BUILD, "i7-codex-test-writer-r5", "i7-claude-test-writer-r6", BUILD])
        self.assertEqual(result.get("review"), "pass", result)

    def test_review_role_routes_to_writers_first(self):
        order, result = self.returned([DONE, DONE], role="test_writer")
        self.assertEqual(order, ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4", BUILD])
        self.assertEqual(result.get("review"), "pass", result)

    def test_final_role_routes_to_writers_first(self):
        order, result = self.returned([DONE, DONE], final=True, role="test_writer")
        self.assertEqual(order, ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4", BUILD])
        self.assertEqual(result.get("review"), "pass", result)

    def test_resume_same_fix_keeps_first_report(self):
        order, result = self.returned([DONE, WRONG, RUNNING, DENIED, DONE], resume=True)
        self.assertEqual(order, [BUILD, "i7-codex-test-writer-r3", "i7-claude-test-writer-r4", BUILD, BUILD])
        self.assertEqual(result.get("reason"), "coordinator_decision", result)

    def test_text_alone_starts_builder_before_writers(self):
        order, result = self.returned([DONE, WRONG, DONE])
        self.assertEqual(order, [BUILD, "i7-codex-test-writer-r3", "i7-claude-test-writer-r4", BUILD])
        self.assertEqual(result.get("review"), "pass", result)

    def test_first_report_after_review_gets_new_writers(self):
        order, result = self.returned([WRONG, DONE, WRONG, DONE])
        self.assertEqual(order, [BUILD, "i7-codex-test-writer-r5", "i7-claude-test-writer-r6", BUILD])
        self.assertEqual(result.get("review"), "pass", result)

    def test_second_report_in_same_fix_escalates(self):
        order, result = self.returned([WRONG, DONE, WRONG, DENIED, DONE])
        self.assertEqual(order, [BUILD, "i7-codex-test-writer-r5", "i7-claude-test-writer-r6", BUILD])
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertIn("第 2 次回報測試有誤", result["blocker"])
