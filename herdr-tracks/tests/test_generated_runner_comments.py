import json
import os
import sys
import unittest
from pathlib import Path

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "gates"))
import _paths
import body_lint
import cleanup
import handoff
import lead_io
import round_restart
from test_lead_run import GOOD_BUILD, make, ok
from test_lead_whitelist_flow import CHECKS
from test_red_by_tester_chain import CHAIN, RecordsIO, chain_drive

HEAD = "ab" * 20


class GeneratedRunnerComments(unittest.TestCase):
    def test_strengthening_decision_comment(self):
        wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=["要求加強測試"],
                     needs_decision="none")
        first = dict(wrong, blockers=["測試前提缺少暫存目錄"])
        drive = chain_drive(builder=[ok(first), ok(wrong), ok(GOOD_BUILD)])
        runner, _, _ = make(_paths.tmpdir(), drive=drive, resolved=CHAIN, io=self.io)
        shell = runner.sh

        def run(argv, timeout=None):
            if "--category" in argv:
                checks = {key: dict(command=f"verify {key}", result="通過", passed=True)
                          for key in CHECKS}
                return 0, json.dumps(dict(category="strengthen_tests", allowed=True, checks=checks))
            return shell(argv, timeout=timeout)

        runner.sh = run
        runner.verify(7)
        self.assert_message("[decision:lead-", "decision")

    def test_cleanup_comment(self):
        def run(argv, timeout=None):
            result = {"results": [], "skipped": []}
            body = cleanup.render_comment(7, 12, HEAD[:12], result, self.runner.ws)
            Path(argv[argv.index("--comment-out") + 1]).write_text(body, encoding="utf-8")
            return 0, "{}"

        self.runner.sh = run
        self.runner.cleanup(7)
        self.assert_message("cleanup-i7-pr12")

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

    def send_cleanup(self, **result):
        def run(argv, timeout=None):
            body = cleanup.render_comment(7, 12, HEAD[:12], result, self.runner.ws)
            Path(argv[argv.index("--comment-out") + 1]).write_text(body, encoding="utf-8")
            return int(bool(result["results"])), "{}"

        self.runner.sh = run
        self.runner.cleanup(7)

    def test_failed_cleanup_comment_has_evidence_for_each_blocker(self):
        failed = [dict(kind="worktree", id=f"feat/7-{name}", name=f"worktree/7/{name}", status="failed", output="boom")
                  for name in ("demo", "docs")]
        with self.assertRaises(lead_io.GhError):
            self.send_cleanup(results=failed, skipped=[])
        self.assert_message("cleanup-i7-pr12")
        block = handoff.parse(self.sent[0])
        self.assertEqual((block["status"], len(block["blockers"])), ("failed", 2))

    def test_cleanup_comment_with_invalid_text_is_still_delivered(self):
        reason = "程序可能仍在執行"
        self.send_cleanup(results=[], skipped=[dict(what="tab w1:t8", reason=reason)])
        self.assert_message("cleanup-i7-pr12")
        self.assertNotIn(reason, self.sent[0])

    def test_new_round_comment(self):
        self.runner.start_round(1)
        self.assert_message("review-round-1")
