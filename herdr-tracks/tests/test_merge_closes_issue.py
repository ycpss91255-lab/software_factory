import json
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_merge_binding import BIND, io_for, view  # noqa: E402


STATE_VIEW = ["gh", "issue", "view", "7", "-R", "org/repo", "--json", "state"]


def state(s):
    return 0, json.dumps({"state": s})


def merged_with_issue(*states, close_rc=0):
    io, r = io_for([view(), view(state="MERGED")])
    r.rules.insert(0, {"prefix": STATE_VIEW, "rc": 0, "out": "", "seq": list(states)})
    r.rules.insert(0, {"prefix": ["gh", "issue", "close", "7"], "rc": close_rc, "out": "", "seq": None})
    return io, r


def calls(r, *prefix):
    return [c for c in r.cmds() if c[:len(prefix)] == list(prefix)]


class CloseLinkedIssueTest(unittest.TestCase):
    def test_an_issue_left_open_after_the_merge_is_closed_and_confirmed(self):
        io, r = merged_with_issue(state("OPEN"), state("CLOSED"))
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(calls(r, "gh", "issue", "close", "7")), 1)
        self.assertGreaterEqual(len(calls(r, "gh", "issue", "view", "7")), 2)

    def test_an_issue_already_closed_by_the_merge_is_not_closed_again(self):
        io, r = merged_with_issue(state("CLOSED"))
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(calls(r, "gh", "issue", "close"), [])
        self.assertEqual(len(calls(r, "gh", "issue", "view", "7")), 1)

    def test_an_issue_that_stays_open_is_reported(self):
        for states, rc in (((state("OPEN"), state("OPEN")), 0), ((state("OPEN"),), 1), (((0, ""),), 0)):
            io, r = merged_with_issue(*states, close_rc=rc)
            with self.assertRaises(lead_io.GhError) as cm:
                io.merge(7, BIND)
            self.assertIn("#7", str(cm.exception))

    def test_a_pr_found_already_merged_still_confirms_the_issue(self):
        io, r = io_for([view(state="MERGED")])
        r.rules.insert(0, {"prefix": STATE_VIEW, "rc": 0, "out": "", "seq": [state("OPEN"), state("CLOSED")]})
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(calls(r, "gh", "issue", "close", "7")), 1)


    def test_gh_hints_mixed_into_the_answers_are_tolerated(self):
        hint = "\nhint: a newer version of gh is available\n"
        io, r = merged_with_issue((0, json.dumps({"state": "CLOSED"}) + hint))
        r.rules.insert(0, {"prefix": ["gh", "pr", "checks"], "rc": 0, "seq": None,
                           "out": json.dumps([{"name": "ci", "bucket": "pass"}]) + hint})
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(calls(r, "gh", "issue", "close"), [])


if __name__ == "__main__":
    unittest.main()
