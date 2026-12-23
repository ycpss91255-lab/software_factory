import json
import unittest
from pathlib import Path

import _paths
from test_cap_decision import BUILDER, CHAIN, CapIO, decisions, lead, lead_run, make
from test_lead_run import ok
from test_red_by_tester_chain import WROTE, chain_drive, val

SYNC = "請 builder 先同步目標分支。"
AGAIN = "同步後仍有缺漏，請再修正一次。"
FIX = ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4", BUILDER]


class Interrupted(Exception):
    pass


class ReturnFixFirstTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = CapIO()
        self.identity = Path(self.tmp, "p_ws", ".herdr-tracks", "identity", "i7-builder.json")
        with self.assertRaises(Interrupted):
            self.resume()
        self.assertEqual(self.order[:3], ["i7-codex-test-writer", "i7-claude-test-writer-r2", BUILDER])

    def decide(self, kind):
        text = SYNC if kind == "return" else "同意繼續審查。"
        self.io.comment(7, decisions.coordinator_comment(kind, "#898", text, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, text))

    def resume(self, push=False, interrupt=False):
        self.order = []
        self.roles = []
        drive = chain_drive()
        drive.on("test-writer", ok(dict(WROTE, red_commits=[], summary="同步分支不需新測試")))

        def dispatch(argv):
            name = val(argv, "--name")
            self.order.append(name)
            if "review-" in name or "tester" in name or (interrupt and name == BUILDER):
                raise Interrupted(name)
            if name == BUILDER or "test-writer" in name:
                self.roles.append(json.loads(self.identity.read_text())["role"])
            if name == BUILDER and push:
                self.io.head = "b" * 40
            return drive(argv)

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        runner.config = str(Path(self.tmp, "cfg.toml"))
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def test_return_fixes_before_review_but_approve_goes_directly_to_review(self):
        for kind in ("approve", "return"):
            self.decide(kind)
            with self.assertRaises(Interrupted):
                self.resume(push=True)
            expected = FIX if kind == "return" else []
            self.assertEqual(self.order[:-1], expected)
            self.assertRegex(self.order[-1], "review-|tester")
        self.assertEqual(self.roles, ["test_writer", "test_writer", "builder"])

    def test_head_changed_after_return_before_resume_skips_fix(self):
        self.decide("return")
        self.io.head = "c" * 40
        try:
            result = self.resume()
        except Interrupted:
            self.assertEqual(self.order[:-1], [])
            self.assertRegex(self.order[-1], "review-|tester")
        else:
            self.fail(f"續跑未直接審查，派工 {self.order}，狀態 {result['status']}")

    def test_interrupted_fix_resumes_at_builder_once(self):
        self.decide("return")
        with self.assertRaises(Interrupted):
            self.resume(interrupt=True)
        self.assertEqual(self.order, FIX)
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], [BUILDER])
        self.assertRegex(self.order[-1], "review-|tester")
        with self.assertRaises(Interrupted):
            self.resume()
        self.assertEqual(self.order[:-1], [])
        self.assertRegex(self.order[-1], "review-|tester")

    def test_unchanged_head_reports_and_never_repeats_fix(self):
        self.decide("return")
        before = len(self.io.records)
        try:
            result = self.resume()
        except Interrupted:
            self.fail(f"head 未變卻派出 {self.order}")
        self.assertEqual(self.order, FIX)
        self.assertEqual(result["status"], "blocked")
        reports = [r["body"] for r in self.io.records[before:]]
        self.assertTrue(any("head" in body and "未變" in body for body in reports), reports)
        self.assertIsNone(lead_run.apply_decision(self.io, 7, SYNC))
        self.assertEqual(self.resume()["status"], "blocked")
        self.assertEqual(self.order, [])

    def test_each_new_return_decision_triggers_its_own_fix(self):
        self.decide("return")
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.io.comment(7, decisions.coordinator_comment("return", "#898", AGAIN, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, AGAIN))
        with self.assertRaises(Interrupted):
            self.resume(interrupt=True)
        self.assertEqual(self.order, ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6", BUILDER])


class ReturnBeforePrTest(unittest.TestCase):
    decide = ReturnFixFirstTest.decide
    resume = ReturnFixFirstTest.resume

    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = CapIO()
        self.identity = Path(self.tmp, "p_ws", ".herdr-tracks", "identity", "i7-builder.json")

    def test_return_before_pr_resumes_the_builder_without_new_writers(self):
        opened = self.io.pr_state
        self.io.pr_state = lambda issue: None
        self.decide("return")
        with self.assertRaises(Interrupted):
            self.resume(interrupt=True)
        self.assertEqual(self.order, ["i7-codex-test-writer", "i7-claude-test-writer-r2", BUILDER])
        self.io.pr_state = opened
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], [BUILDER])
        self.assertRegex(self.order[-1], "review-|tester")
