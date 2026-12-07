import json
import unittest

import _paths  # noqa: F401
import lead_run  # noqa: E402


class ReviewsGh:
    def __init__(self):
        self.calls = []

    def gh(self, *a):
        self.calls.append(a)
        if a[:2] == ("pr", "view"):
            return json.dumps({
                "title": "T", "body": "B", "files": [], "commits": [],
                "comments": [{"body": "較早的留言", "author": {"login": "rev"}, "createdAt": "2026-12-08T01:00:00Z"}],
                "reviews": [{"body": "## final-r1 最後把關", "author": {"login": "fin-acct"},
                             "submittedAt": "2026-12-08T02:00:00Z", "state": "COMMENTED"}]})
        return ""


class SnapshotReviewsTest(unittest.TestCase):
    def test_review_bodies_are_part_of_the_snapshot_after_earlier_comments(self):
        snap = lead_run.fetch_snapshot(ReviewsGh(), "o/r", 12)
        self.assertEqual([(c["author"], c["body"]) for c in snap["comments"]],
                         [("rev", "較早的留言"), ("fin-acct", "## final-r1 最後把關")])


if __name__ == "__main__":
    unittest.main()
