import json
import unittest

import _paths
import lead
import lead_run
from test_lead_run import make
from test_review_handoff_gate import GOOD, cmt
from test_stale_verdict import HEAD_A, HEAD_B
from test_two_stage_review import FINAL_PASS, LeadIO, TWO, called, two_stage


FAILURE = "full-suite 失敗 (exit 1)"
BUG = "parse() 未檢查空字串"


class ReturnedPatchTest(unittest.TestCase):
    def second_review(self, final=False, changed=False):
        from test_review_writer_rounds import BUILD, DONE, Flow, problem

        fixes = dict(verdict="fixes", summary=BUG, fixes=[dict(issue=BUG, needs_decision="none")],
                     return_reasons=["defect"])
        flow = Flow([DONE], reviews=[] if final else [[problem(BUG, needs_decision="none")]] * 2,
                    finals=[fixes, fixes] if final else [])
        runner, _, _ = make(flow.tmp, drive=flow.drive, resolved=TWO, io=flow.io,
                            patch_id_fn=lambda: flow.head if changed else "72d530d0613f")
        runner.bind(flow.io)
        flow.runner = runner
        first = runner.verify(7)
        self.assertEqual(first.get("review"), "return", first)
        self.assertIn(BUG, first["feedback"])
        self.assertEqual(flow.fix(first, "b"), [BUILD])
        before = len(called(flow))
        io = LeadIO([])
        io.verify = runner.verify
        io.local_fix = runner.local_fix
        code = lead_run.exit_code(lead.run_issue(7, io, max_failures=0)["status"])
        return called(flow)[before:], code, io.log, "\n".join(io.comments)

    def assert_reviewed_again(self, final):
        names, code, log, feedback = self.second_review(final)
        self.assertIn("i7-codex-review-spec-r2", names)
        self.assertIn("i7-codex-review-standards-r2", names)
        if final:
            self.assertIn("i7-claude-review-final-r2", names)
        self.assertEqual(code, 2, feedback)
        self.assertIn("同一問題第二次審查退回", feedback)
        self.assertFalse(any(x[0] == "fix" for x in log))
        self.assertNotIn("merge", log)

    def test_new_head_same_patch_rechecks_finding(self):
        self.assert_reviewed_again(False)

    def test_new_head_same_patch_rechecks_final_fix(self):
        self.assert_reviewed_again(True)

    def test_fresh_review_repeats_finding_fixed_in_reused_round(self):
        from test_review_writer_rounds import BUILD, DONE, Flow, problem

        flow = Flow([DONE], reviews=[[problem(BUG, needs_decision="none")]] * 2)
        runner, _, _ = make(flow.tmp, drive=flow.drive, resolved=TWO, io=flow.io,
                            patch_id_fn=lambda: flow.head if flow.head.startswith("c") else "72d530d0613f")
        runner.bind(flow.io)
        flow.runner = runner
        first = runner.verify(7)
        self.assertEqual(first.get("review"), "return", first)
        self.assertIn(BUG, first["feedback"])
        before = len(called(flow))
        reused = runner.verify(7)
        self.assertEqual(called(flow)[before:], [])
        self.assertEqual(reused.get("review"), "return", reused)
        self.assertIn(BUG, reused["feedback"])
        self.assertEqual(flow.fix(reused, "c"), [BUILD])
        before = len(called(flow))
        io = LeadIO([])
        io.verify = runner.verify
        io.local_fix = runner.local_fix
        result = lead.run_issue(7, io, max_failures=0)
        self.assertTrue(any("review-spec" in name for name in called(flow)[before:]))
        self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
        self.assertFalse(any(entry[0] == "fix" for entry in io.log), io.log)
        self.assertIn("同一問題第二次審查退回", "\n".join(io.comments))

    def test_fresh_review_repeating_finding_still_escalates(self):
        names, code, log, feedback = self.second_review(changed=True)
        self.assertTrue(any("review-spec" in name for name in names))
        self.assertEqual(code, 2)
        self.assertFalse(any(x[0] == "fix" for x in log))
        self.assertIn("同一問題第二次審查退回", feedback)



class ReuseSuiteTest(unittest.TestCase):
    def sync(self, fixes):
        passed = dict(FINAL_PASS, return_reasons=[])
        fixes = [x if isinstance(x, dict) else dict(issue=x, needs_decision="none") for x in fixes]
        issues = [x["issue"] for x in fixes]
        bugs = [x for x in fixes if x["issue"] == BUG]
        reasons = ["defect" if item == BUG else "full_suite" for item in issues]
        first = dict(verdict="fixes", summary="需修正", fixes=fixes, return_reasons=reasons) if bugs else passed
        second = dict(first, fixes=bugs, return_reasons=["defect"]) if bugs else passed
        s = two_stage(final=(first, second))
        runner, _, _ = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO,
                            patch_id_fn=lambda: "72d530d0613f")
        rows = {}
        head = HEAD_A
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=head, head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=head, comments=list(s.io.snap.get("comments") or []))

        def statuses(*args):
            for sha, row in rows.items():
                if any(f"commits/{sha}/statuses" in arg for arg in args):
                    return json.dumps([[row]])
            return "[]"

        def start(name):
            if "review-final" in name:
                round_id = "final-r1" if head == HEAD_A else "final-r2"
                s.io.snap.setdefault("comments", []).append(
                    cmt(dict(GOOD, head_sha=head, task_hash=round_id), author="fin-acct",
                        prose=f"## {round_id} 最後把關"))
                task = s.drive.tasks[name][-1]
                self.assertTrue(any("full_suite.py" in line and f"--head {head}" in line for line in task.splitlines()))
                record()

        def record():
            failed = head == HEAD_A and issues == [FAILURE]
            rows[head] = dict(context="full-suite", creator={"login": "fin-acct"},
                              state="failure" if failed else "success",
                              description=f"test --all (exit {int(failed)}) tests=1")
            return int(failed), rows[head]["description"]

        def command(argv, **kw):
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                return record()
            return shell(argv, **kw)

        shell, runner.sh = runner.sh, command
        s.io.gh = statuses
        s.drive.after_start = start
        result = runner.verify(7)
        self.assertEqual(result["review"], "return" if fixes else "pass", result)
        self.assertIn(HEAD_A, rows)
        head = HEAD_B
        s.io.snap = dict(s.io.snap, head_sha=head)
        before = len(called(s))
        io = LeadIO([])
        io.verify = runner.verify
        io.merge_guard = runner.merge_guard
        io.local_fix = runner.local_fix

        def merge(issue, binding):
            self.assertEqual(binding["head_sha"], HEAD_B)
            self.assertIn(HEAD_B, rows)
            return LeadIO.merge(io, issue)

        io.merge = merge
        code = lead_run.exit_code(lead.run_issue(7, io, max_failures=0)["status"])
        return called(s)[before:], code, io.log, "\n".join(io.comments)

    def assert_retested(self, fixes):
        names, code, log, _ = self.sync(fixes)
        self.assertEqual(names, ["i7-claude-review-final-r2"], log)
        self.assertEqual(code, 0, log)
        self.assertIn("merge", log)

    def test_suite_failure_clears_after_sync(self):
        self.assert_retested([FAILURE])

    def test_previous_pass_requires_new_suite(self):
        self.assert_retested([])

    def test_code_finding_still_blocks_merge_after_sync(self):
        for fixes in ([BUG], [BUG, FAILURE]):
            with self.subTest(fixes=fixes):
                names, code, log, feedback = self.sync(fixes)
                self.assertIn("i7-codex-review-spec-r2", names)
                self.assertIn("i7-codex-review-standards-r2", names)
                self.assertEqual(names[-1], "i7-claude-review-final-r2")
                self.assertNotEqual(code, 0)
                self.assertNotIn("merge", log)
                self.assertIn(BUG, feedback)
                self.assertNotIn(FAILURE, feedback)

    def assert_dispatched_once(self, fixes):
        _, _, log, feedback = self.sync(fixes)
        sent = [entry[1] for entry in log if entry[0] == "fix"]
        self.assertEqual(len(sent), 1, feedback)
        self.assertIn(BUG, sent[0])
        self.assertNotIn(FAILURE, sent[0])
        self.assertNotIn("merge", log)

    def test_sync_dispatches_code_finding_marked_none(self):
        self.assert_dispatched_once([dict(issue=BUG, needs_decision="none")])

    def test_sync_ignores_scope_of_cleared_suite_failure(self):
        self.assert_dispatched_once([
            dict(issue=FAILURE, needs_decision="scope"),
            dict(issue=BUG, needs_decision="none"),
        ])

    def test_sync_preserves_scope_after_suite_failure(self):
        _, code, log, feedback = self.sync([
            dict(issue=FAILURE, needs_decision="none"),
            dict(issue=BUG, needs_decision="scope"),
        ])
        self.assertEqual(code, 2, log)
        self.assertFalse(any(entry[0] == "fix" for entry in log), log)
        self.assertNotIn("merge", log)
        self.assertNotIn(FAILURE, feedback)
        self.assertIn(f"{BUG}（needs_decision=scope）", feedback)
