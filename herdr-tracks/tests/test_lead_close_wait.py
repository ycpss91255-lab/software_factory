import json

import _paths
import test_merge_stale_base
from test_approve_in_process import ApprovalCase


class OpenIssueScreens(test_merge_stale_base.QueryScreens):
    def __init__(self, failures):
        super().__init__()
        self.failures = dict(failures)
        self.closed = False

    def gh(self, args, env):
        if args[:2] == ["issue", "close"]:
            self.closed = True
            return ""
        out = super().gh(args, env)
        if args[:2] == ["issue", "view"]:
            return json.dumps(dict(json.loads(out), state="CLOSED" if self.closed else "OPEN"))
        if args[:2] == ["pr", "list"] and self.merged:
            return json.dumps([dict(pr, state="MERGED") for pr in json.loads(out)])
        return out


class CloseWaitTest(ApprovalCase):
    def wait(self, seconds):
        if self.screen.failed:
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 100)
        super().wait(seconds)

    def finishes(self, failures):
        self.screen = OpenIssueScreens(failures)
        self.completed(_paths.tmpdir())
        failed = [op for op, count in failures.items() for _ in range(count)]
        self.assertTrue(self.screen.closed)
        self.assertEqual(self.screen.failed, failed)
        self.assertEqual(self.screen.waits, [60] * len(failed))
        self.assertEqual(self.screen.attempts, 1)
        self.assertEqual(self.screen.repeated, [])
        self.assertEqual(self.screen.events, [])
        self.assertTrue(self.screen.cleanup)

    def test_open_issue_is_closed_after_transient_failure(self):
        for op, count in (("issue state", 0), ("issue state", 1), ("issue close", 1)):
            with self.subTest(op=op, failures=count):
                self.finishes({op: count})
