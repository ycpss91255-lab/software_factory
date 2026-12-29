import json
import unittest
from unittest.mock import patch

import _paths
import decisions
import lead
import lead_run
import test_lead_local_decisions as local
import test_lead_local_premise as premise
from test_cap_decision import BUILDER
from test_lead_run import GOOD_BUILD, SNAP, finding, make, ok
from test_lead_run_sync_limit import BehindIO
from test_red_by_tester_chain import CHAIN, chain_drive, names, val
from test_review_writer_rounds import SHA, problem

REASON = "輸出少一欄"
TEXT = "請再修正一次，更新提交後重新驗收。"


class DecisionCountTest(unittest.TestCase):
    def start(self, source):
        self.source = source
        self.tmp = _paths.tmpdir()
        self.io = BehindIO()
        self.io.conflicts = 0
        self.io.snap = dict(SNAP, commits=[dict(sha=SHA, subject="docs(x): 說明（#7）", body="",
                                                author_email="bld@users.noreply.github.com",
                                                files=[dict(path="docs/a.md", additions=1, deletions=0)])])
        self.heads = iter("bcdef0123456789")

    def failed_head(self, text):
        return any(head * 40 in text for head in self.bad)

    def run_lead(self, failures, bad, builds=None, interrupt=False):
        self.bad = bad if self.source == "suite" else ""
        self.io.conflicts = failures if self.source == "sync" else 0
        count = dict(review=failures, suite=int(failures == 3), sync=0, handoff=int(bool(failures)))[self.source]
        reviews = [finding("spec", [dict(problem(REASON, needs_decision="none"), file=f"{self.io.head[0]}{i}.py")])
                   for i in range(count)]
        drive = chain_drive(builds)
        self.drive = drive
        drive.on("review-spec", *[ok(item) for item in reviews], ok(finding("spec")))

        def dispatch(argv):
            if self.source == "handoff" and self.io.head == "c" * 40 and "review-spec" in val(argv, "--name"):
                if interrupt:
                    return 5, json.dumps({"status": "running", "agent_status": "working"})
                self.io.corrected = True
            response = drive(argv)
            if val(argv, "--name") == BUILDER:
                self.io.head = next(self.heads) * 40
            return response

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: "p-same" if self.source == "sync" else self.io.head)
        shell = runner.sh

        def run(argv, **options):
            if any(str(arg).endswith("full_suite.py") for arg in argv):
                return 1, "FAIL: test_demo (test_x.DemoTest)\nRan 3 tests in 0.1s\nFAILED (failures=1)"
            return shell(argv, **options)

        def statuses(io, *args):
            bad = self.failed_head(" ".join(map(str, args)))
            return json.dumps([[dict(context="full-suite", state="failure" if bad else "success",
                                     creator={"login": login}, description=f"test --all (exit {int(bad)}) tests=1")
                                for login in ("tst", "acc-acct", "fin-acct")]])

        runner.sh = run
        runner.bind(self.io)
        if interrupt and self.source != "handoff":
            action = "sync_base" if self.source == "sync" else "fix"
            dispatch_fix = getattr(self.io, action)

            def stop_at_limit(issue, feedback):
                if self.io.head == "c" * 40:
                    raise lead_run.Waiting("running")
                return dispatch_fix(issue, feedback)

            setattr(self.io, action, stop_at_limit)
        with patch.object(BehindIO, "gh", statuses):
            result = lead.run_issue(7, self.io, max_failures=1)
        return lead_run.exit_code(result["status"]), names(drive).count(BUILDER)

    def test_interrupted_event_counts_once(self):
        for source in ("review", "suite", "sync", "handoff", "handoff_bad", "tests_wrong"):
            with self.subTest(source=source):
                if source == "tests_wrong":
                    case = premise.LocalPremiseTest()
                    self.addCleanup(case.doCleanups)
                    case.interrupt = True
                    with self.assertRaises(lead_run.Waiting):
                        case.by_builder()
                    runner, _, _ = make(case.tmp, drive=case.dispatch, io=case.io, resolved=CHAIN,
                                        patch_id_fn=lambda: case.io.head)
                    runner.sh = case.shell
                    runner.bind(case.io)
                    result = lead.run_issue(7, case.io, max_failures=1)
                    self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
                    self.assertEqual(names(case.drive).count(BUILDER), 3)
                    continue
                handoff = source.startswith("handoff")
                self.start("handoff" if handoff else source)
                if handoff:
                    snap = self.io.snap
                    self.io = local.FormatIO()
                    self.io.snap = snap
                    self.io.body_at_limit = SNAP["body"]
                    self.io.redone = (dict(local.BAD, next="補交後仍缺欄位") if source == "handoff_bad"
                                      else dict(local.GOOD, task_hash="spec-r1"))
                with self.assertRaises(lead_run.Waiting):
                    self.run_lead(3 if source == "suite" else 2, "c", interrupt=True)
                self.assertEqual(names(self.drive).count(BUILDER), 2)
                records = [body for body in self.io.issue_comments(7) if "[decision:lead-" in body]
                self.assertEqual(len(records), 1)
                code, builds = self.run_lead(int(source == "sync"), "c")
                if handoff:
                    self.assertTrue(self.io.corrected, (code, self.io.held))
                self.assertEqual(builds, int(not handoff), (code, self.io.held))
                self.assertEqual([body for body in self.io.issue_comments(7) if "[decision:lead-" in body], records)
                self.assertEqual(code, 2 if source == "handoff_bad" else 0)
                self.assertEqual("needs-coordinator" in self.io.held, source == "handoff_bad")

    def test_decision_resets_once_after_blocked_builder(self):
        good = ok(GOOD_BUILD)
        blocked = ok(dict(GOOD_BUILD, status="blocked_real", blockers=["缺權限"], needs_decision="permission"))
        for kind in ("approve", "return"):
            for has_pr in (True, False):
                with self.subTest(kind=kind, has_pr=has_pr):
                    self.start("review")
                    self.assertEqual(self.run_lead(2, "", [good, good, blocked]), (2, 3))
                    self.assertIn("缺權限", self.io.issue_comments(7)[-1])
                    current = self.io.pr_state
                    before = self.io.head
                    if not has_pr:
                        self.io.pr_state = lambda issue: None if self.io.head == before else current(issue)
                    self.io.comment(7, decisions.coordinator_comment(kind, "#852", TEXT, "2026-12-30"))
                    self.assertIsNone(lead_run.apply_decision(self.io, 7, TEXT))
                    failures = 1 if has_pr else 2
                    code, count = self.run_lead(failures, "", [good] * failures + [blocked])
                    self.assertEqual((code, count), (2, failures + 1), self.io.issue_comments(7)[-1])
                    self.assertIn("缺權限", self.io.issue_comments(7)[-1])
                    self.assertEqual(self.run_lead(1, ""), (2, 1))
                    self.assertIn("needs-coordinator", self.io.held)

    def test_new_decision_resets_every_local_limit(self):
        for source in ("review", "suite", "sync"):
            with self.subTest(source=source):
                self.start(source)
                self.assertEqual(self.run_lead(3, "cd"), (2, 3))
                if source != "sync":
                    self.assertEqual(self.run_lead(1, "d"), (2, 0))
                self.io.comment(7, decisions.coordinator_comment("return", "#852", TEXT, "2026-12-24"))
                self.assertIsNone(lead_run.apply_decision(self.io, 7, TEXT))
                self.assertEqual(self.run_lead(1, "e"), (0, 2), self.io.issue_comments(7)[-1])
                self.assertNotIn("needs-coordinator", self.io.held)


if __name__ == "__main__":
    unittest.main()
