import fcntl
import json
import subprocess
from pathlib import Path

import _paths
from test_approve_in_process import ApprovalCase
from test_lead_on_demand import JudgmentScreens


class MergeScreens(JudgmentScreens):
    def __init__(self):
        super().__init__(0)
        self.merged = False
        self.accept_first = False
        self.offline = False
        self.attempts = 0
        self.waits = []
        self.cleanup = False
        self.repeated = []

    def drive(self, argv):
        if self.attempts:
            self.repeated.append(argv[argv.index("--name") + 1])
        return super().drive(argv)

    def gh(self, args, env):
        if args[:2] == ["api", "graphql"]:
            pr = dict(state="MERGED" if self.merged else "OPEN", mergeable="MERGEABLE")
            return json.dumps(dict(data=dict(repository=dict(pullRequest=pr))))
        if args[0] == "api" and "/compare/" in args[1]:
            return '{"behind_by":0}'
        if args[:2] == ["pr", "checks"]:
            return '[{"name":"ci","bucket":"pass"}]'
        out = super().gh(args, env)
        if args[:2] in (["pr", "view"], ["issue", "view"]) and not self.merged:
            return json.dumps(dict(json.loads(out), state="OPEN"))
        return out

    def run(self, argv, **kw):
        if argv[:3] == ["gh", "pr", "merge"]:
            self.attempts += 1
            if self.attempts == 1:
                self.merged = self.accept_first
                self.offline = True
            else:
                self.merged = True
                return subprocess.CompletedProcess(argv, 0, "", "")
        if self.offline and argv[0] == "gh" and argv[1] != "auth" and argv[1:3] != ["pr", "view"]:
            return subprocess.CompletedProcess(argv, 1, "", "network timeout")
        if any(str(arg).endswith("/cleanup.py") for arg in argv):
            self.cleanup = True
        return super().run(argv, **kw)


class MergeWaitTest(ApprovalCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.screen = MergeScreens()
        self.recover = True

    def wait(self, seconds):
        if self.screen.offline:
            with Path(self.tmp, "box", "lead-7.lock").open() as probe:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.screen.waits.append(seconds)
            self.assertLessEqual(len(self.screen.waits), 61)
            if self.recover:
                self.screen.offline = False
        super().wait(seconds)

    def test_retry_merge_after_timeout(self):
        self.completed(self.tmp)
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.attempts, 2)
        self.assertTrue(self.screen.merged)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])

    def test_finish_after_lost_merge_response(self):
        self.screen.accept_first = True
        self.completed(self.tmp)
        self.assertEqual(self.screen.waits, [60])
        self.assertEqual(self.screen.attempts, 1)
        self.assertTrue(self.screen.merged)
        self.assertTrue(self.screen.cleanup)
        self.assertEqual(self.screen.events, [])
        self.assertEqual(self.screen.repeated, [])
