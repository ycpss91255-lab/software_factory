import json
import unittest

import _paths  # noqa: F401
import lead_io
from test_merge_binding import BIND, SHA, io_for, merges, view
from test_merge_conflict_queue import status, with_graphql

FAILED = (1, "HTTP 503")


def ok(data):
    return 0, json.dumps(data)


def queued_pr(compare, queue=True):
    io, run, enqueued = with_graphql(io_for([view(), view(state="MERGED")]),
                                     [status(queue=queue), status(state="MERGED", queue=queue)])
    io.merge_guard = True
    rc, out = compare
    run.on("gh", "api", f"repos/org/repo/compare/agent...{SHA}", rc=rc, out=out)
    return io, run, enqueued


class QueueConfigTest(unittest.TestCase):
    def test_declared_tests_skip_compare_only_with_queue(self):
        io, run, enqueued = queued_pr(ok(dict(behind_by=250)), queue=False)
        io.queue_runs_tests = True
        with self.assertRaises(lead_io.StaleBaseError):
            io.merge(7, BIND)
        self.assertEqual(merges(run), [])
        self.assertEqual(enqueued, [])

        io, run, _ = queued_pr(ok(dict(behind_by=0)))
        io.queue_runs_tests = True
        self.assertEqual(io.merge(7, BIND)["pr"], 12)
        self.assertEqual(len(merges(run)), 1)
        self.assertEqual([cmd[2] for cmd in run.cmds() if cmd[:2] == ["gh", "api"]
                          and "/compare/" in cmd[2]], [])

    def test_only_boolean_queue_setting_is_valid(self):
        for value in ("true", "false", 1, 0, [], {}):
            for queue in (True, False):
                with self.subTest(value=value, queue=queue):
                    io, run, enqueued = queued_pr(ok(dict(behind_by=0)), queue)
                    io.queue_runs_tests = value
                    with self.assertRaisesRegex(lead_io.MergeError, "queue_runs_tests"):
                        io.merge(7, BIND)
                    self.assertEqual(merges(run), [])
                    self.assertEqual(enqueued, [])

    def test_queue_history_cannot_replace_declaration(self):
        for setting in ({}, {"queue_runs_tests": False}):
            with self.subTest(setting=setting):
                io, run, enqueued = queued_pr(ok(dict(behind_by=250, ahead_by=41)))
                for key, value in setting.items():
                    setattr(io, key, value)
                group = dict(id=42, event="merge_group", head_branch="gh-readonly-queue/agent/pr-11-abc",
                             head_sha="c" * 40, status="completed", conclusion="success")
                rules = dict(type="required_status_checks", parameters={"required_status_checks": [{"context": "ci"}]})
                run.on("gh", "api", "repos/org/repo/rules/branches/agent", out=json.dumps([rules]))
                run.on("gh", "api", "repos/org/repo/actions/runs?event=merge_group",
                       out=json.dumps({"workflow_runs": [group]}))
                run.on("gh", "api", "repos/org/repo/actions/runs/42/jobs",
                       out=json.dumps({"jobs": [dict(name="ci", status="completed", conclusion="success")]}))
                with self.assertRaises(lead_io.StaleBaseError) as caught:
                    io.merge(7, BIND)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])
                self.assertRegex(str(caught.exception), r"(?i)queue|佇列")
                self.assertRegex(str(caught.exception), r"未宣告|未設定|沒有宣告|未明確")
                self.assertIn("測試", str(caught.exception))
                self.assertIn("同步", str(caught.exception))

    def test_queue_with_unusable_compare_does_not_merge(self):
        for name, compare in [("lookup failed", FAILED), ("behind count missing", ok(dict(ahead_by=41)))]:
            with self.subTest(name):
                io, run, enqueued = queued_pr(compare)
                with self.assertRaises(lead_io.MergeError) as caught:
                    io.merge(7, BIND)
                self.assertNotIsInstance(caught.exception, lead_io.StaleBaseError)
                self.assertEqual(merges(run), [])
                self.assertEqual(enqueued, [])

    def test_queue_sends_stale_head_to_sync(self):
        io, run, enqueued = queued_pr(ok(dict(behind_by=250, ahead_by=41)))
        with self.assertRaises(lead_io.StaleBaseError) as caught:
            io.merge(7, BIND)
        self.assertEqual((caught.exception.pr, caught.exception.base), (12, "agent"))
        self.assertIn("同步", str(caught.exception))
        self.assertEqual(merges(run), [])
        self.assertEqual(enqueued, [])


if __name__ == "__main__":
    unittest.main()
