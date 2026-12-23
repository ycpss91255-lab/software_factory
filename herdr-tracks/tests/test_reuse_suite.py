import json
import unittest

import _paths
import lead
import lead_run
from test_lead_run import make, ok
from test_review_handoff_gate import GOOD, cmt
from test_stale_verdict import HEAD_A, HEAD_B
from test_two_stage_review import FINAL_PASS, LeadIO, TWO, called, two_stage


FAILURE = "full-suite 失敗 (exit 1)"
BUG = "parse() 未檢查空字串"


class ReuseSuiteTest(unittest.TestCase):
    def sync(self, fixes):
        passed = dict(FINAL_PASS, return_reasons=[])
        reasons = [code for item, code in ((BUG, "defect"), (FAILURE, "full_suite")) if item in fixes]
        first = dict(verdict="fixes", summary="需修正", fixes=fixes, return_reasons=reasons) if fixes else passed
        s = two_stage(final=(first, dict(first, fixes=[BUG], return_reasons=["defect"]) if BUG in fixes else passed))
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
            failed = head == HEAD_A and fixes == [FAILURE]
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
        s.drive.on("review-final", ok(FINAL_PASS))
        s.io.snap = dict(s.io.snap, head_sha=head)
        before = len(called(s))
        io = LeadIO([])
        io.verify = runner.verify
        io.merge_guard = runner.merge_guard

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
