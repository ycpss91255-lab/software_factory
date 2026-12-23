import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import _paths
import body_lint
import lead_io
import round_restart
from test_lead_run import make
from test_red_by_tester_chain import RecordsIO

HEAD = "ab" * 20


class GeneratedRunnerComments(unittest.TestCase):
    def test_reused_round_comment(self):
        pid = "cd" * 20
        round_restart.record_verdict(self.runner.box, 7, 1, 12, pid, True, "", head=HEAD)
        self.runner.reuse_round(2, pid=pid)
        self.assert_message("review-reuse-2")

    def setUp(self):
        self.sent = []
        forge = lead_io.LeadIO("o/r", "lead-acct", run=self.gh)
        self.io = RecordsIO()
        self.io.issue_url = forge.issue_url
        self.io.comment = forge.comment
        self.runner, _, _ = make(_paths.tmpdir(), io=self.io)
        self.runner.ctx.update(pr=12, head=HEAD)

    def gh(self, cmd, env, stdin=None, **kwargs):
        if cmd[1:3] == ["auth", "token"]:
            return 0, "dummy"
        if cmd[1:3] == ["api", "user"]:
            return 0, "lead-acct"
        if cmd[1:4] == ["issue", "comment", "7"]:
            self.sent.append(stdin)
            return 0, self.io.issue_url(7) + "#issuecomment-1"
        raise AssertionError(cmd)

    def assert_message(self, marker, kind="handoff", head=HEAD):
        messages = [body for body in self.sent if marker in body]
        self.assertEqual(len(messages), 1, self.sent)
        body = messages[0]
        self.assertEqual(body_lint.check_comment(body, kind), [])
        prose = body.split("```json")[0]
        sources = (self.io.issue_url(7), "https://github.com/o/r/pull/12", head)
        self.assertTrue(any(source in prose for source in sources), prose)

    def test_new_round_comment(self):
        self.runner.start_round(1)
        self.assert_message("review-round-1")
