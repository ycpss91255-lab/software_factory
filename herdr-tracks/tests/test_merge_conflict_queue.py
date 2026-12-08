import json
import unittest

import _paths  # noqa: F401
import lead_io  # noqa: E402
from test_merge_binding import BIND, SHA, io_for, merges, view  # noqa: E402


def status(state="OPEN", mergeable="MERGEABLE", mss="CLEAN", entry=None, queue=True, sha=SHA):
    return 0, json.dumps({"data": {"repository": {
        "mergeQueue": {"id": "MQ_x"} if queue else None,
        "pullRequest": {"id": "PR_x", "state": state, "headRefOid": sha, "baseRefName": "agent",
                        "mergeable": mergeable, "mergeStateStatus": mss,
                        "mergeQueueEntry": {"state": entry} if entry else None}}}})


PILOT_A = status(mergeable="CONFLICTING", mss="DIRTY")


def with_graphql(io_r, statuses, enqueue=(0, json.dumps({"data": {"enqueuePullRequest": {"mergeQueueEntry": {"state": "QUEUED"}}}}))):
    io, r = io_r
    seq = list(statuses)
    enq = []
    base = r.__class__.__call__

    def call(self, cmd, env=None, stdin=None):
        if cmd[:3] == ["gh", "api", "graphql"]:
            self.calls.append((list(cmd), (env or {}).get("GH_TOKEN")))
            if any("enqueuePullRequest" in a for a in cmd):
                enq.append(list(cmd))
                return enqueue
            return seq.pop(0) if len(seq) > 1 else seq[0]
        return base(self, cmd, env, stdin)

    r.__class__ = type("GqlRun", (r.__class__,), {"__call__": call})
    return io, r, enq


class PreMergeConflictTest(unittest.TestCase):
    def test_pilot_a_conflicting_dirty_pr_is_not_merged_and_not_waited_on(self):
        io, r, _ = with_graphql(io_for([view(), view(), view()]), [PILOT_A])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])
        self.assertEqual(type(cm.exception).__name__, "MergeConflictError")
        self.assertIn("DIRTY", str(cm.exception))
        self.assertNotIn("逾時", str(cm.exception))
        self.assertEqual(getattr(cm.exception, "pr", None), 12)
        self.assertEqual(getattr(cm.exception, "base", None), "agent")

    def test_behind_is_also_sent_back_before_merging(self):
        io, r, _ = with_graphql(io_for([view(), view(), view()]), [status(mss="BEHIND")])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])
        self.assertEqual(type(cm.exception).__name__, "MergeConflictError")

    def test_conflict_is_checked_before_waiting_for_required_checks(self):
        io, r, _ = with_graphql(io_for([view(), view(), view()]), [PILOT_A])
        r.on("gh", "pr", "checks", rc=0, out=json.dumps([{"name": "ci", "bucket": "pending"}]))
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(type(cm.exception).__name__, "MergeConflictError")

    def test_unknown_mergeability_does_not_block_the_merge(self):
        io, r, _ = with_graphql(io_for([view(), view(state="MERGED")]), [status(mergeable="UNKNOWN", mss="UNKNOWN")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(merges(r)), 1)

    def test_blocked_or_unstable_does_not_block_the_merge(self):
        for mss in ("BLOCKED", "UNSTABLE", "CLEAN"):
            io, r, _ = with_graphql(io_for([view(), view(state="MERGED")]), [status(mss=mss), status(state="MERGED")])
            self.assertEqual(io.merge(7, BIND)["pr"], 12, mss)
            self.assertEqual(len(merges(r)), 1, mss)


if __name__ == "__main__":
    unittest.main()
