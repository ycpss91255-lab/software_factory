import json
import unittest

import _paths  # noqa: F401
import lead  # noqa: E402
import lead_io  # noqa: E402
from test_merge_binding import BIND, SHA, io_for, merges, view  # noqa: E402


def status(state="OPEN", mergeable="MERGEABLE", mss="CLEAN", entry=None, queue=True, sha=SHA, reason=None):
    return 0, json.dumps({"data": {"repository": {
        "mergeQueue": {"id": "MQ_x"} if queue else None,
        "pullRequest": {"id": "PR_x", "state": state, "headRefOid": sha, "baseRefName": "agent",
                        "mergeable": mergeable, "mergeStateStatus": mss,
                        "timelineItems": {"nodes": [{"__typename": "RemovedFromMergeQueueEvent",
                                                     "reason": reason}] if reason else []},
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

    def test_unknown_first_read_is_reread_before_merging_so_a_conflict_is_caught(self):
        io, r, _ = with_graphql(io_for([view(), view(), view()]), [status(mergeable="UNKNOWN", mss="UNKNOWN"), PILOT_A])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(merges(r), [])
        self.assertEqual(type(cm.exception).__name__, "MergeConflictError")

    def test_blocked_or_unstable_does_not_block_the_merge(self):
        for mss in ("BLOCKED", "UNSTABLE", "CLEAN"):
            io, r, _ = with_graphql(io_for([view(), view(state="MERGED")]), [status(mss=mss), status(state="MERGED")])
            self.assertEqual(io.merge(7, BIND)["pr"], 12, mss)
            self.assertEqual(len(merges(r)), 1, mss)


def team(views, statuses):
    io, r, enq = with_graphql(io_for(views), statuses)
    fixes, comments = [], []
    io._verifier = lambda issue: {"gates_ok": True, "review": "pass", "binding": dict(BIND)}
    io._fixer = lambda issue, fb: fixes.append(fb)
    io._cleaner = lambda issue: None
    io.comment = lambda issue, body: comments.append(body) or "https://github.com/org/repo/issues/7#issuecomment-1"
    return io, r, fixes, comments


class RunIssueConflictRoutingTest(unittest.TestCase):
    def test_conflict_sends_the_builder_a_merge_base_fix_round_then_merges(self):
        io, r, fixes, _ = team([view(), view(), view(state="MERGED")], [PILOT_A, status(), status(state="MERGED")])
        res = lead.run_issue(7, io)
        self.assertEqual(len(fixes), 1)
        fb = fixes[0]
        self.assertIn("origin/agent", fb)
        self.assertIn("merge commit", fb)
        self.assertIn("rebase", fb)
        self.assertIn("push", fb)
        self.assertEqual(res["status"], "done")
        self.assertEqual(len(merges(r)), 1)

    def test_fix_round_names_the_permitted_merge_command_and_the_blocked_path_for_real_conflicts(self):
        io, r, fixes, _ = team([view(), view(), view(state="MERGED")], [PILOT_A, status(), status(state="MERGED")])
        lead.run_issue(7, io)
        fb = fixes[0]
        self.assertIn("git merge --no-edit origin/agent", fb)
        self.assertIn("blocked_real", fb)
        self.assertIn("commit_tdd", fb)

    def test_conflict_that_persists_escalates_after_the_failure_limit(self):
        io, r, fixes, comments = team([view()], [PILOT_A])
        res = lead.run_issue(7, io, max_failures=3)
        self.assertEqual(len(fixes), 3)
        self.assertEqual(merges(r), [])
        self.assertEqual(res["status"], "blocked")
        self.assertTrue(any("衝突" in c and "逾時" not in c for c in comments))


QUEUE_MSG = "! The merge strategy for agent is set by the merge queue"


def arg(cmd, key):
    hit = [a for a in cmd if a.startswith(key + "=")]
    return hit[0].split("=", 1)[1] if hit else None


class EnqueueFallbackTest(unittest.TestCase):
    def test_merge_command_that_did_not_enqueue_is_enqueued_via_graphql_with_the_bound_head(self):
        io, r, enq = with_graphql(io_for([view(), view(), view(state="MERGED")], merge_out=QUEUE_MSG),
                                  [status(), status(), status(entry="QUEUED")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(enq), 1)
        self.assertEqual(arg(enq[0], "id"), "PR_x")
        self.assertEqual(arg(enq[0], "sha"), SHA)
        self.assertIn("expectedHeadOid", " ".join(enq[0]))

    def test_nonzero_exit_with_the_queue_message_is_enqueued_instead_of_reported_as_rejected(self):
        io, r, enq = with_graphql(io_for([view(), view(), view(state="MERGED")], merge_rc=1, merge_out=QUEUE_MSG),
                                  [status(), status(), status(entry="QUEUED")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(enq), 1)

    def test_failed_enqueue_is_reported_without_waiting_for_the_timeout(self):
        io, r, enq = with_graphql(io_for([view(), view(), view()], merge_out=QUEUE_MSG), [status(), status()],
                                  enqueue=(1, json.dumps({"errors": [{"message": "Pull request is not mergeable"}]})))
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(len(enq), 1)
        self.assertIn("merge queue", str(cm.exception))
        self.assertIn("Pull request is not mergeable", str(cm.exception))
        self.assertNotIn("逾時", str(cm.exception))

    def test_already_queued_after_the_merge_command_is_not_enqueued_again(self):
        io, r, enq = with_graphql(io_for([view(), view(), view(state="MERGED")]),
                                  [status(), status(entry="AWAITING_CHECKS")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(enq, [])

    def test_base_without_a_merge_queue_is_not_enqueued(self):
        io, r, enq = with_graphql(io_for([view(), view(), view(state="MERGED")]),
                                  [status(queue=False), status(queue=False)])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(enq, [])

    def test_merged_right_after_the_merge_command_is_not_enqueued(self):
        io, r, enq = with_graphql(io_for([view(), view(state="MERGED")]), [status(), status(state="MERGED")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(enq, [])


OPEN_VIEWS = [view()] * 3
COMPARE = f"repos/org/repo/compare/{SHA}...agent"
MERGE_SHA = "c" * 40


def removed(r, included, failures=0, later=()):
    parent = "b" * 40
    commit = {"sha": MERGE_SHA, "parents": [{"sha": parent}, {"sha": SHA if included else "d" * 40}]}
    comparison = {"status": "ahead" if included else "diverged", "ahead_by": 1 + len(later),
                  "behind_by": 0 if included else 1, "commits": [commit, *later],
                  "merge_base_commit": {"sha": SHA if included else parent}}
    r.on("gh", "api", COMPARE, seq=[(1, "HTTP 503")] * failures + [(0, json.dumps(comparison))])


class QueueRemovalTest(unittest.TestCase):
    def test_open_pr_with_confirmed_merge_finishes_team_cleanup(self):
        io, r, fixes, _ = team(OPEN_VIEWS, [status(), status(entry="QUEUED"), status(reason="already_merged")])
        removed(r, True)
        cleaned = []
        io._cleaner = cleaned.append
        self.assertEqual(lead.run_issue(7, io)["status"], "done")
        self.assertEqual(cleaned, [7])
        self.assertEqual(fixes, [])

    def test_target_query_retries_after_503_before_accepting_head(self):
        io, r, _ = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason="already_merged")])
        removed(r, True, failures=1)
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        calls = r.cmds()
        queries = [i for i, c in enumerate(calls) if c[:3] == ["gh", "api", COMPARE]]
        self.assertGreaterEqual(len(queries), 2)
        self.assertFalse(any(c[:3] == ["gh", "issue", "close"] for c in calls[:queries[1]]))
        self.assertEqual(len(merges(r)), 1)

    def test_target_query_that_keeps_failing_is_neither_merged_nor_reported_as_unmerged(self):
        io, r, _ = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason="already_merged")])
        r.on("gh", "api", COMPARE, rc=1, out="HTTP 503")
        with self.assertRaises(lead_io.GhError) as cm:
            io.merge(7, BIND)
        self.assertNotIn("未合併", str(cm.exception))
        self.assertGreaterEqual(len([c for c in r.cmds() if c[:3] == ["gh", "api", COMPARE]]), 2)
        self.assertFalse(any(c[:3] == ["gh", "issue", "close"] for c in r.cmds()))

    def test_missing_head_reports_removal_reason_even_if_already_merged(self):
        for reason in ("checks_failed", "already_merged"):
            with self.subTest(reason=reason):
                io, r, _ = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason=reason)])
                removed(r, False)
                with self.assertRaisesRegex(lead_io.MergeError, reason):
                    io.merge(7, BIND)
                self.assertFalse(any(c[:3] == ["gh", "issue", "close"] for c in r.cmds()))

    def test_open_pr_with_included_head_records_merge_and_closes_issue(self):
        io, r, _ = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason="already_merged")])
        removed(r, True)
        r.on("gh", "issue", "view", "7", "-R", io.repo, "--json", "state",
             seq=[(0, '{"state":"OPEN"}'), (0, '{"state":"CLOSED"}')])
        r.on("gh", "issue", "view", out="[]")
        result = io.merge(7, BIND)
        self.assertEqual(result["pr"], 12)
        self.assertEqual(result["head_sha"], SHA[:12])
        self.assertIn(MERGE_SHA, result.values())
        self.assertTrue(any(c[:4] == ["gh", "issue", "close", "7"] for c in r.cmds()))

    def test_recorded_merge_is_the_commit_that_brought_the_head_not_the_newest_target_commit(self):
        io, r, _ = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason="already_merged")])
        newest = {"sha": "e" * 40, "parents": [{"sha": MERGE_SHA}, {"sha": "f" * 40}]}
        removed(r, True, later=[newest])
        result = io.merge(7, BIND)
        self.assertIn(MERGE_SHA, result.values())
        self.assertNotIn(newest["sha"], result.values())

    def test_entry_that_disappears_while_the_pr_stays_open_is_reported_before_the_timeout(self):
        io, r, enq = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(reason="checks_failed")])
        removed(r, False)
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertNotIn("逾時", str(cm.exception))
        self.assertIn("移出 merge queue", str(cm.exception))
        self.assertNotIsInstance(cm.exception, lead_io.ClosedUnmergedError)
        self.assertEqual(enq, [])

    def test_unmergeable_entry_is_reported_as_queue_failure(self):
        io, r, enq = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), status(entry="UNMERGEABLE")])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertNotIn("逾時", str(cm.exception))
        self.assertIn("UNMERGEABLE", str(cm.exception))

    def test_removed_because_of_a_new_conflict_goes_to_the_merge_base_fix_path(self):
        io, r, enq = with_graphql(io_for(OPEN_VIEWS), [status(), status(entry="QUEUED"), PILOT_A])
        with self.assertRaises(lead_io.MergeError) as cm:
            io.merge(7, BIND)
        self.assertEqual(type(cm.exception).__name__, "MergeConflictError")

    def test_entry_not_yet_visible_right_after_enqueue_gets_one_poll_of_grace(self):
        io, r, enq = with_graphql(io_for([view(), view(), view(), view(state="MERGED")]),
                                  [status(), status(), status(), status(entry="QUEUED")])
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(enq), 1)


if __name__ == "__main__":
    unittest.main()
