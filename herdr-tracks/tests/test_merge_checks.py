import json
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_merge_binding import BIND, io_for, merges, view  # noqa: E402


def checks(*buckets):
    return json.dumps([{"name": f"ci-{i}", "bucket": b} for i, b in enumerate(buckets)])


def with_checks(rc, out):
    io, r = io_for([view(), view(state="MERGED")])
    r.rules.insert(0, {"prefix": ["gh", "pr", "checks"], "rc": rc, "out": out, "seq": None})
    return io, r


def checks_calls(r):
    return [c for c in r.cmds() if c[:3] == ["gh", "pr", "checks"]]


class RequiredChecksTest(unittest.TestCase):
    def test_a_failed_required_check_blocks_the_merge_command(self):
        io, r = with_checks(1, checks("pass", "fail"))
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertIn("ci-1", str(cm.exception))
        self.assertEqual(merges(r), [])
        self.assertIn("--required", checks_calls(r)[0])

    def test_a_pending_or_cancelled_required_check_blocks_the_merge_command(self):
        for rc, out in ((8, checks("pass", "pending")), (1, checks("cancel"))):
            io, r = with_checks(rc, out)
            with self.assertRaises(lead_io.MergeError):
                io.merge(7, BIND)
            self.assertEqual(merges(r), [])

    def test_an_unreadable_checks_answer_blocks_the_merge_command(self):
        io, r = with_checks(1, "HTTP 502: Bad Gateway")
        with self.assertRaises(lead_io.MergeError):
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])

    def test_passing_or_skipped_required_checks_allow_the_merge(self):
        io, r = with_checks(0, checks("pass", "skipping"))
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(merges(r)), 1)

    def test_a_repo_without_checks_still_merges(self):
        io, r = with_checks(1, "no checks reported on the 'feat/7-demo' branch")
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(merges(r)), 1)
        self.assertEqual(len(checks_calls(r)), 1)


if __name__ == "__main__":
    unittest.main()
