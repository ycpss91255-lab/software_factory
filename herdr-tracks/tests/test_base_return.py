import json
import unittest

import _paths  # noqa: F401
from test_lead_run import make
from test_reuse_suite import BUG, FAILURE
from test_stale_verdict import HEAD_A, HEAD_B
from test_two_stage_review import FINAL_PASS, TWO, called, two_stage


BEHIND = "分支落後，缺少 base 的修正，請合併 origin/agent"


class BaseReturnTest(unittest.TestCase):
    def retry(self, fixes, head=HEAD_B, patch="same"):
        reasons = [code for item, code in ((BEHIND, "behind_base"), (FAILURE, "full_suite")) if item in fixes]
        if any(item not in (BEHIND, FAILURE) for item in fixes):
            reasons.append("defect")
        first = dict(verdict="fixes", summary="需修正", fixes=fixes, return_reasons=reasons)
        s = two_stage(final=(first, dict(FINAL_PASS, return_reasons=[])))
        current, pid = HEAD_A, "same"

        def dispatch(argv):
            nonlocal current, pid
            result = s.drive(argv)
            if called(s).count("i7-codex-builder") > 1:
                current, pid = head, patch
                s.io.snap = dict(s.io.snap, head_sha=current)
            return result

        runner, _, _ = make(s.tmp, drive=dispatch, io=s.io, herdr_run=s.fh, resolved=TWO,
                            patch_id_fn=lambda: pid)
        shell = runner.sh

        def git(argv, timeout=None):
            if "rev-list" in argv and "--count" in argv:
                return 0, "2" if current == HEAD_A else "0"
            return shell(argv, timeout)

        runner.sh = git
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=current,
                                         head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=current)
        rows = {}

        def start(name):
            if "review-final" in name:
                failed = current == HEAD_A and FAILURE in fixes
                rows[current] = dict(context="full-suite", creator={"login": "fin-acct"},
                                     state="failure" if failed else "success",
                                     description=f"test --all (exit {int(failed)}) tests=1")

        def statuses(*args):
            for sha, row in rows.items():
                if any(f"commits/{sha}/statuses" in arg for arg in args):
                    return json.dumps([[row]])
            return "[]"

        s.drive.after_start = start
        s.io.gh = statuses
        result = runner.verify(7)
        self.assertEqual(result["review"], "return", result)
        self.assertIn(fixes[0], result["feedback"])
        runner.fix(7, result["feedback"])
        before = len(called(s))
        result = runner.verify(7)
        for name in called(s)[before:]:
            if "review-final" in name and head != HEAD_A:
                self.assertTrue(any("full_suite.py" in line and f"--head {head}" in line
                                    for line in s.drive.tasks[name][-1].splitlines()))
        return called(s)[before:], runner.fix_rounds(), result

    def test_base_sync_repeats_only_final_without_review_failure(self):
        for fixes in ([BEHIND], [BEHIND, FAILURE], [FAILURE]):
            with self.subTest(fixes=fixes):
                names, count, result = self.retry(fixes)
                self.assertEqual((names, count, result["review"]), (["i7-claude-review-final-r2"], 0, "pass"))
        for patch in ("extra-file", "conflict-edit"):
            with self.subTest(patch=patch):
                names, count, review = self.retry([BEHIND], patch=patch)
                self.assertEqual(count, 1)
                self.assertIn("i7-codex-review-spec-r2", names)
                self.assertIn("i7-codex-review-standards-r2", names)
                self.assertEqual(names[-1], "i7-claude-review-final-r2")
                self.assertEqual(review["review"], "pass")
        with self.subTest(head=HEAD_A):
            names, count, review = self.retry([BEHIND], head=HEAD_A)
            self.assertEqual((names, count), ([], 1))
            self.assertTrue(review.get("blocker"), review)
        with self.subTest(other=BUG):
            names, count, result = self.retry([BEHIND, BUG])
            self.assertIn("i7-codex-review-spec-r2", names)
            self.assertIn("i7-codex-review-standards-r2", names)
            self.assertEqual((names[-1], count, result["review"]), ("i7-claude-review-final-r2", 1, "pass"))

    def test_ci_or_unclear_return_requires_fresh_review_on_new_head(self):
        for reason in ("CI 檢查失敗，原因待查", "驗收未通過，原因不明"):
            with self.subTest(reason=reason):
                names, _, result = self.retry([reason])
                self.assertIn("i7-claude-review-final-r2", names)
                self.assertEqual(result["review"], "pass", result)
