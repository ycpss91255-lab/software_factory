import json
from _snapshot_gh import snapshot_reply
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402
from test_gate_fail_count import cmt  # noqa: E402
from test_two_stage_review import two_stage  # noqa: E402

HEAD = "c" * 40
GOOD = {"phase": "review", "role": "reviewer", "issue": 7, "pr": 12, "head_sha": HEAD, "status": "ok",
        "decisions": [], "blockers": [], "next": "lead 判定是否合併", "task_hash": "final-r1"}
BAD = {k: v for k, v in GOOD.items() if k != "task_hash"}


class ReviewsGh:
    def __init__(self):
        self.calls = []

    def gh(self, *a):
        self.calls.append(a)
        if a[:2] in (("pr", "view"), ("api", "graphql")):
            return snapshot_reply(a, {
                "title": "T", "body": "B", "files": [], "commits": [{"oid": HEAD}],
                "comments": [{"body": "較早的留言", "author": {"login": "rev"}, "createdAt": "2026-12-08T01:00:00Z"}],
                "reviews": [{"body": "## final-r1 最後把關", "author": {"login": "fin-acct"},
                             "submittedAt": "2026-12-08T02:00:00Z", "state": "COMMENTED"}]})
        if a == ("api", f"repos/o/r/commits/{HEAD}"):
            return json.dumps({"commit": {"message": "docs(x): 說明（#7）"}, "files": []})
        return ""


class SnapshotReviewsTest(unittest.TestCase):
    def test_review_bodies_are_part_of_the_snapshot_after_earlier_comments(self):
        snap = lead_run.fetch_snapshot(ReviewsGh(), "o/r", 12)
        self.assertEqual([(c["author"], c["body"]) for c in snap["comments"]],
                         [("rev", "較早的留言"), ("fin-acct", "## final-r1 最後把關")])


class MergeGuardHandoffTest(unittest.TestCase):
    def passed(self):
        s = two_stage()
        self.assertEqual(s.r.verify(7)["review"], "pass")
        self.assertIsNone(s.r.merge_guard(7, None))
        return s

    def test_a_bad_final_handoff_posted_after_the_review_blocks_the_merge(self):
        s = self.passed()
        base = list(s.io.snap.get("comments", []))
        s.io.snap = dict(s.io.snap, comments=base + [cmt(BAD, author="fin-acct", prose="## final-r1 最後把關")])
        why = s.r.merge_guard(7, None)
        self.assertIsNotNone(why)
        self.assertIn("handoff_schema", why)
        s.io.snap = dict(s.io.snap, comments=base + [cmt(BAD, author="fin-acct", prose="## final-r1 最後把關"),
                                                     cmt(GOOD, author="fin-acct", prose="## final-r1 最後把關")])
        self.assertIsNone(s.r.merge_guard(7, None))



class FinalHandoffHeadTest(unittest.TestCase):
    def bound(self):
        s = two_stage()
        s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": HEAD, "head_ref": "feat/7-demo"}
        self.assertEqual(s.r.verify(7)["review"], "pass")
        return s, {"repo": "o/r", "pr": 12, "base": "agent", "head_sha": HEAD}

    def with_final(self, s, head):
        base = [c for c in s.io.snap.get("comments", []) if c.get("author") != "fin-acct"]
        s.io.snap = dict(s.io.snap, comments=base + [cmt(dict(GOOD, head_sha=head), author="fin-acct",
                                                         prose="## final-r1 最後把關")])

    def test_a_final_handoff_for_another_head_blocks_the_merge(self):
        s, binding = self.bound()
        self.with_final(s, "d" * 40)
        why = s.r.merge_guard(7, binding)
        self.assertIsNotNone(why)
        self.assertIn("d" * 12, why)

    def test_a_final_handoff_for_the_bound_head_allows_the_merge(self):
        s, binding = self.bound()
        self.with_final(s, HEAD)
        self.assertIsNone(s.r.merge_guard(7, binding))


if __name__ == "__main__":
    unittest.main()
