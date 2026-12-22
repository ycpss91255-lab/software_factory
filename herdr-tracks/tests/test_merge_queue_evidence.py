import json
import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, SHA, io_for, merges, view
from test_merge_conflict_queue import status, with_graphql

FAILED = (1, "HTTP 503")


def ok(data):
    return 0, json.dumps(data)


def required(*checks):
    return ok([{"type": "required_status_checks", "parameters": {"required_status_checks": list(checks)}}])


def runs(base="agent"):
    return ok({"workflow_runs": [dict(id=42, event="merge_group", head_sha="c" * 40, status="completed",
                                      conclusion="success", head_branch=f"gh-readonly-queue/{base}/pr-11-abc")]})


def jobs(**conclusions):
    return ok({"jobs": [dict(name=name, status="completed", conclusion=conclusion)
                        for name, conclusion in conclusions.items()]})


BOTH = required({"context": "unit"}, {"context": "lint"})
RAN = jobs(unit="success", lint="success")


def answer(run, rules, group, ran, compare):
    for path, (rc, out) in [
        ("rules/branches/agent", rules),
        ("actions/runs?event=merge_group", group),
        ("actions/runs/42/jobs", ran),
        (f"compare/agent...{SHA}", compare),
    ]:
        run.on("gh", "api", f"repos/org/repo/{path}", rc=rc, out=out)


def queued_pr(rules, group, ran, compare):
    io, run, enqueued = with_graphql(io_for([view(), view(state="MERGED")]), [status(), status(state="MERGED")])
    io.merge_guard = lambda issue, binding=None: None
    answer(run, rules, group, ran, compare)
    return io, run, enqueued


class QueueEvidenceTest(unittest.TestCase):
    def test_same_name_without_required_integration_requires_sync(self):
        rules = required({"context": "unit", "integration_id": 123})
        for source in [{}, {"app": {"id": 456}}]:
            with self.subTest(source=source):
                job = dict(name="unit", status="completed", conclusion="success", **source)
                io, run, enqueued = queued_pr(rules, runs(), ok({"jobs": [job]}), ok(dict(behind_by=250)))
                with self.assertRaises(lead_io.StaleBaseError):
                    io.merge(7, BIND)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])

    def test_incomplete_queue_evidence_requires_current_base(self):
        behind = ok(dict(behind_by=250, ahead_by=41))
        with self.subTest("every required check ran in the queue"):
            io, run, _ = queued_pr(BOTH, runs(), RAN, behind)
            self.assertEqual(io.merge(7, BIND)["pr"], 12)
            self.assertEqual(len(merges(run)), 1)
        for name, rules, group, ran in [
            ("rules are not a list", ok({"message": "unexpected"}), runs(), RAN),
            ("required check has no context", required({}), runs(), RAN),
            ("queue runs lookup failed", BOTH, FAILED, RAN),
            ("queue runs field missing", BOTH, ok({}), RAN),
            ("queue never ran", BOTH, ok({"workflow_runs": []}), RAN),
            ("queue ran for another branch", BOTH, runs("main"), RAN),
            ("jobs lookup failed", BOTH, runs(), FAILED),
            ("jobs field missing", BOTH, runs(), ok({})),
            ("another job ran", BOTH, runs(), jobs(docs="success")),
            ("one required check did not run", BOTH, runs(), jobs(unit="success")),
            ("one required check was skipped", BOTH, runs(), jobs(unit="success", lint="skipped")),
        ]:
            with self.subTest(name):
                io, run, enqueued = queued_pr(rules, group, ran, behind)
                with self.assertRaises(lead_io.StaleBaseError):
                    io.merge(7, BIND)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])

    def test_unverified_queue_with_unusable_compare_does_not_merge(self):
        for name, compare in [("lookup failed", FAILED), ("behind count missing", ok(dict(ahead_by=41)))]:
            with self.subTest(name):
                io, run, enqueued = queued_pr(ok([]), ok({"workflow_runs": []}), ok({"jobs": []}), compare)
                with self.assertRaises(lead_io.MergeError) as caught:
                    io.merge(7, BIND)
                self.assertNotIsInstance(caught.exception, lead_io.StaleBaseError)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])

    def test_unverified_queue_sends_stale_head_to_sync(self):
        io, run, enqueued = queued_pr(ok([]), runs(), RAN, ok(dict(behind_by=250, ahead_by=41)))
        with self.assertRaises(lead_io.StaleBaseError) as caught:
            io.merge(7, BIND)
        self.assertEqual((caught.exception.pr, caught.exception.base), (12, "agent"))
        self.assertIn("同步", str(caught.exception))
        self.assertEqual(merges(run), [])
        self.assertEqual(enqueued, [])


if __name__ == "__main__":
    unittest.main()
