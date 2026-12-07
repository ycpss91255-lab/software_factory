import json
import unittest

import _paths  # noqa: F401
import lead  # noqa: E402
import lead_io  # noqa: E402
from test_lead import OK, FakeIO  # noqa: E402
from test_merge_binding import BIND, io_for, merges, view  # noqa: E402


def answer(*buckets):
    rc = 8 if "pending" in buckets else 0
    return rc, json.dumps([{"name": f"ci-{i}", "bucket": b} for i, b in enumerate(buckets)])


def polled(*seq):
    io, r = io_for([view(), view(state="MERGED")])
    r.rules.insert(0, {"prefix": ["gh", "pr", "checks"], "rc": 0, "out": "", "seq": list(seq)})
    return io, r


def checks_calls(r):
    return [c for c in r.cmds() if c[:3] == ["gh", "pr", "checks"]]


class PendingChecksTest(unittest.TestCase):
    def test_pending_checks_are_polled_until_they_pass_then_merged(self):
        io, r = polled(answer("pass", "pending"), answer("pass", "pending"), answer("pass", "pass"))
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(checks_calls(r)), 3)
        self.assertEqual(len(merges(r)), 1)

    def test_checks_still_pending_at_the_timeout_raise_a_pending_error_without_merging(self):
        io, r = polled(answer("pending"))
        start = io._clock()
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertGreaterEqual(io._clock() - start, io.merge_timeout)
        self.assertGreater(len(checks_calls(r)), 1)
        self.assertIn("ci-0", str(cm.exception))
        self.assertIn("仍未跑完", str(cm.exception))
        self.assertEqual(merges(r), [])

    def test_a_failure_after_pending_is_refused_without_waiting_for_the_timeout(self):
        io, r = polled(answer("pending"), answer("fail"))
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertIn("ci-0=fail", str(cm.exception))
        self.assertEqual(len(checks_calls(r)), 2)
        self.assertEqual(merges(r), [])


class PendingEscalationTest(unittest.TestCase):
    def test_checks_still_pending_escalate_to_the_coordinator(self):
        real, _ = polled(answer("pending"))

        class IO(FakeIO):
            def merge(self, issue):
                self.log.append("merge")
                return real.merge(issue, BIND)
        io = IO([OK])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "blocked")
        self.assertIn(("label", "needs-coordinator"), io.log)
        self.assertNotIn("cleanup", io.log)


if __name__ == "__main__":
    unittest.main()
