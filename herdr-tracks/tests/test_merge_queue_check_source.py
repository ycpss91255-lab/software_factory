import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, merges
from test_merge_queue_evidence import FAILED, jobs, ok, queued_pr, required, runs

GROUP = "c" * 40
RULES = required({"context": "unit", "integration_id": 123})


def check_run(**source):
    return dict(id=9, name="unit", head_sha=GROUP, status="completed", conclusion="success", **source)


def checked_pr(rules, check_runs):
    io, run, enqueued = queued_pr(rules, runs(), jobs(unit="success"), ok(dict(behind_by=250, ahead_by=41)))
    rc, out = check_runs
    run.on("gh", "api", f"repos/org/repo/commits/{GROUP}/check-runs", rc=rc, out=out)
    return io, run, enqueued


class QueueCheckSourceTest(unittest.TestCase):
    def test_required_integration_is_verified_from_queue_commit_check_runs(self):
        with self.subTest("required integration ran the check"):
            io, run, _ = checked_pr(RULES, ok({"check_runs": [check_run(app={"id": 123})]}))
            self.assertEqual(io.merge(7, BIND)["pr"], 12)
            self.assertEqual(len(merges(run)), 1)
        both = required({"context": "unit", "integration_id": 123}, {"context": "unit", "integration_id": 456})
        for name, rules, check_runs in [
            ("another integration ran the check", RULES, ok({"check_runs": [check_run(app={"id": 456})]})),
            ("only one of two integrations ran the check", both, ok({"check_runs": [check_run(app={"id": 123})]})),
            ("check runs lookup failed", RULES, FAILED),
            ("check runs field missing", RULES, ok({})),
            ("check run has no app", RULES, ok({"check_runs": [check_run(app=None)]})),
        ]:
            with self.subTest(name):
                io, run, enqueued = checked_pr(rules, check_runs)
                with self.assertRaises(lead_io.StaleBaseError):
                    io.merge(7, BIND)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])


if __name__ == "__main__":
    unittest.main()
