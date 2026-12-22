import json
from pathlib import Path
import shlex
import subprocess
import unittest

import _paths
import lead
import lead_run
import test_suite_integration as suite
from test_lead_run import ok
from test_review_handoff_gate import GOOD, cmt
from test_two_stage_review import FINAL_PASS, LeadIO, called, two_stage


EARLY = dict(verdict="fixes", summary="完整測試逾時", fixes=["full-suite 仍為 pending"])


class SuiteWaitTest(unittest.TestCase):
    def setUp(self):
        self.s = s = two_stage(final=(EARLY, FINAL_PASS))
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=suite.HEAD, head_ref=s.r.branch)
        s.io.snap = dict(s.io.snap, head_sha=suite.HEAD, comments=list(s.io.snap.get("comments") or []))
        s.io.snap.setdefault("comments", []).append(
            cmt(dict(GOOD, head_sha=suite.HEAD), author="fin-acct", prose="## final-r1 最後把關"))
        s.io.gh = self.statuses
        self.row = dict(context="full-suite", state="pending", creator={"login": "fin-acct"},
                        description="test --all (exit pending) tests=0")
        self.io = LeadIO([])
        self.io.verify = s.r.verify
        self.io.merge_guard = s.r.merge_guard
        self.io.merge = lambda issue, binding: LeadIO.merge(self.io, issue)
        self.process = None
        self.reads = 0

    def statuses(self, *args):
        if not any(f"commits/{suite.HEAD}/statuses" in arg for arg in args):
            return "[]"
        if self.process:
            self.reads += 1
            if self.reads > 1:
                self.finish()
        return json.dumps([[self.row]])

    def start(self, name):
        if "review-final" not in name or self.process:
            return
        fixture = suite.SuiteIntegrationTest()
        fixture.setUp()
        config = Path(fixture.env["HERDR_TRACKS_CONFIG"])
        config.write_text("""[forge]
full_suite_command = "python3 -I -c 'input(); print(\\"tests=1\\")'"
""")
        Path(self.s.r.wt_path).mkdir(parents=True, exist_ok=True)
        task = self.s.drive.tasks[name][-1]
        cmd = shlex.split(next(line for line in task.splitlines() if "full_suite.py" in line and "--pr" in line))
        self.process = subprocess.Popen(cmd, env=fixture.env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        self.addCleanup(self.finish)
        self.assertIn("pending", self.process.stdout.readline())

    def finish(self):
        if self.process and self.process.poll() is None:
            output, _ = self.process.communicate("\n", timeout=10)
            self.assertIn("success", output)
            self.row.update(state="success", description="test --all (exit 0) tests=1")

    def run_lead(self):
        for _ in range(4):
            try:
                return lead_run.exit_code(lead.run_issue(7, self.io, max_failures=0)["status"])
            except lead_run.Waiting:
                self.finish()
        self.fail("完整測試未在有限次續跑內完成判定")

    def test_running_suite_early_return_can_merge_after_success(self):
        self.s.drive.after_start = self.start
        code = self.run_lead()
        self.assertIsNotNone(self.process)
        self.assertEqual(code, 0, self.io.log)
        self.assertIn("merge", self.io.log)
        self.assertEqual(sum("builder" in n for n in called(self.s)), 1)

    def test_interrupted_suite_retries_once_before_escalating_even_on_pass(self):
        self.s.drive.on("review-final", (0, dict(status="ok", result=FINAL_PASS, cached=False)))
        self.assertIn(self.run_lead(), (2, 3))
        self.assertNotIn("merge", self.io.log)
        self.assertEqual(sum("review-final" in n for n in called(self.s)), 2)

    def test_interrupted_suite_can_merge_when_retry_succeeds(self):
        def retry_status(*args):
            if sum("review-final" in n for n in called(self.s)) == 2:
                self.row.update(state="success", description="test --all (exit 0) tests=1")
            return self.statuses(*args)

        self.s.io.gh = retry_status
        self.assertEqual(self.run_lead(), 0)
        self.assertIn("merge", self.io.log)
        self.assertEqual(sum("review-final" in n for n in called(self.s)), 2)

    def test_early_return_during_retry_can_merge_after_success(self):
        def retry_status(*args):
            finals = [n for n in called(self.s) if "review-final" in n]
            if len(finals) == 2:
                self.start(finals[-1])
            return self.statuses(*args)

        self.s.drive.on("review-final", ok(EARLY), ok(EARLY), ok(FINAL_PASS))
        self.s.io.gh = retry_status
        code = self.run_lead()
        self.assertIsNotNone(self.process)
        self.assertEqual(code, 0, self.io.log)
        self.assertIn("merge", self.io.log)
        self.assertEqual(sum("builder" in n for n in called(self.s)), 1)

    def test_final_assignment_requires_waiting_without_estimating_duration(self):
        self.row.update(state="success", description="test --all (exit 0) tests=1")
        self.s.drive.on("review-final", (0, dict(status="ok", result=FINAL_PASS, cached=False)))
        self.assertEqual(self.run_lead(), 0)
        task = self.s.drive.tasks["i7-claude-review-final"][0]
        self.assertTrue(any(any(word in line for word in ("等待", "等到", "須等", "等腳本", "等 full_suite"))
                            and any(word in line for word in ("結束", "完成", "退出"))
                            for line in task.splitlines()), "未要求等待腳本結束")
        self.assertTrue(any(any(word in line for word in ("不得", "不可", "勿", "禁止", "不要"))
                            and any(word in line for word in ("估", "推算", "猜測", "推測"))
                            for line in task.splitlines()), "未禁止自行估算耗時")
