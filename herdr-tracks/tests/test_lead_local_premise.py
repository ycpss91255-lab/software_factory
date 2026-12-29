import json
import unittest
from pathlib import Path

import _paths
import lead
import lead_run
from test_accept_replay import ReplayRepo
from test_cap_decision import BUILDER, CapIO
from test_lead_run import GOOD_BUILD, SNAP, finding, make, ok
from test_lead_whitelist_flow import CHECKS, real_change
from test_red_by_tester_chain import CHAIN, DECISION, chain_drive, names, val
from test_review_writer_rounds import SHA, problem
from test_stale_verdict import SPEC_FAIL

ASSERTION = "        self.assertEqual(value, 3)\n"
PREMISE = "test(calc): premise — 調整前提（#1）\n\n原因：調整前提。"


class PremiseIO(CapIO):
    def merge(self, issue, binding):
        return {"pr": 12, "head_sha": binding["head_sha"][:12]}

    def cleanup(self, issue):
        return None


class LocalPremiseTest(unittest.TestCase):
    def start(self, builds, reviews=(), weaken=False):
        self.io = PremiseIO()
        self.io.snap = dict(SNAP, commits=[dict(sha=SHA, subject="docs(x): 說明（#7）", body="",
                                                author_email="bld@users.noreply.github.com",
                                                files=[dict(path="docs/a.md", additions=1, deletions=0)])])
        self.drive = chain_drive(builds)
        self.drive.on("review-spec", *reviews, ok(finding("spec")))
        self.tmp = _paths.tmpdir()
        runner, _, _ = make(self.tmp, drive=self.dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        real_change(self, runner, "valid")
        self.shell = runner.sh
        self.root = Path(runner.wt_path)
        self.weaken = weaken
        self.premise = self.git("rev-parse", "HEAD")
        self.git("reset", "-q", "--hard", "HEAD^")
        self.io.head = self.git("rev-parse", "HEAD")
        if getattr(self, "unpublished", False):
            self.git("update-ref", "-d", "refs/remotes/origin/feat/7-demo")
        self.adjusted = False
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=1)

    def git(self, *args):
        return ReplayRepo.git(self, *args, cwd=self.root)

    def push(self):
        note = self.root / "NOTE.md"
        note.write_text(f"{len(self.drive.tasks[BUILDER])}\n", encoding="utf-8")
        self.git("add", "NOTE.md")
        self.git("commit", "-q", "-m", "docs(calc): 說明（#1）")
        self.io.head = self.git("rev-parse", "HEAD")
        self.git("update-ref", "refs/remotes/origin/feat/7-demo", self.io.head)

    def dispatch(self, argv):
        code, out = self.drive(argv)
        name = val(argv, "--name")
        if name == BUILDER and '"status": "done"' in out:
            self.push()
        if "test-writer" in name and self.adjusted and getattr(self, "interrupt", False):
            self.interrupt = False
            return 5, json.dumps({"status": "running", "agent_status": "working"})
        if "test-writer" in name and self.due() and not self.adjusted:
            self.adjusted = True
            self.git("cherry-pick", self.premise)
            if self.weaken:
                path = self.root / "tests/test_calc.py"
                source = path.read_text(encoding="utf-8")
                self.assertIn(ASSERTION, source)
                path.write_text(source.replace(ASSERTION, "        self.assertTrue(value)\n"), encoding="utf-8")
                self.git("commit", "-q", "-am", PREMISE)
        return code, out

    def due(self):
        return len(self.drive.tasks.get(BUILDER, [])) == 2

    def assert_adjusted_by_writer(self, result, reason, builds):
        self.assertEqual(lead_run.exit_code(result["status"]), 0, result)
        order = names(self.drive)
        self.assertEqual(order.count(BUILDER), builds)
        last = len(order) - 1 - order[::-1].index(BUILDER)
        writer = order[last - 2]
        self.assertIn("test-writer", writer)
        self.assertIn(reason, self.drive.tasks[writer][-1])
        self.assertTrue(self.adjusted)
        self.assertTrue(any(reason in body and "類別" in body and "依據" in body
                            for body in self.io.issue_comments(7)), self.io.records)
        self.assertNotIn("needs-coordinator", self.io.held)

    def by_builder(self, weaken=False):
        reasons = ["測試前提缺少暫存目錄", "測試前提未使用實際加法，保留原斷言"]
        wrong = [ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[r], needs_decision="none"))
                 for r in reasons]
        return self.start([*wrong, ok(GOOD_BUILD)], weaken=weaken), reasons[1]

    def test_new_premise_problem_returns_to_test_writer_before_builder(self):
        result, reason = self.by_builder()
        self.assert_adjusted_by_writer(result, reason, 3)

    def test_unpublished_premise_uses_writer_start_head(self):
        for weaken in (False, True):
            with self.subTest(weaken=weaken):
                self.unpublished = True
                result, reason = self.by_builder(weaken)
                self.assertTrue(self.adjusted)
                if weaken:
                    self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                    self.assertIn("needs-coordinator", self.io.held)
                    self.assertEqual(names(self.drive).count(BUILDER), 2)
                else:
                    self.assert_adjusted_by_writer(result, reason, 3)

    def test_interrupted_writers_keep_original_premise_base(self):
        for weaken in (False, True):
            with self.subTest(weaken=weaken):
                self.unpublished = self.interrupt = True
                with self.assertRaises(lead_run.Waiting):
                    self.by_builder(weaken)
                self.assertTrue(self.adjusted)
                self.assertEqual(names(self.drive).count(BUILDER), 2)
                runner, _, _ = make(self.tmp, drive=self.dispatch, io=self.io, resolved=CHAIN,
                                    patch_id_fn=lambda: self.io.head)
                runner.sh = self.shell
                runner.bind(self.io)
                result = lead.run_issue(7, self.io, max_failures=1)
                self.assertEqual(lead_run.exit_code(result["status"]), 2 if weaken else 0, result)
                self.assertEqual(names(self.drive).count(BUILDER), 2 if weaken else 3)

    def test_third_tests_wrong_stops_before_another_writer_or_builder(self):
        first = "測試前提缺少暫存目錄"
        second = "測試前提未使用實際加法，保留原斷言"
        for third in (first, "測試前提缺少輸入資料"):
            with self.subTest(third=third):
                wrong = [ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[reason],
                                 needs_decision="none")) for reason in (first, second, third)]
                result = self.start([*wrong, ok(GOOD_BUILD)])
                order = names(self.drive)
                self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                self.assertIn("needs-coordinator", self.io.held)
                self.assertEqual(order.count(BUILDER), 3)
                self.assertEqual(sum("test-writer" in name for name in order), 6)

    def report_wrong(self, tmp, io, reasons, checks=()):
        wrong = [ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[reason], needs_decision="none"))
                 for reason in reasons]
        drive = chain_drive([*wrong, (5, {"status": "running", "agent_status": "working"})])
        runner, _, _ = make(tmp, drive=drive, io=io, resolved=CHAIN)
        shell, answers = runner.sh, iter(checks)

        def run(argv, timeout=None):
            if "lead_decision.py" not in [Path(str(arg)).name for arg in argv]:
                return shell(argv, timeout=timeout)
            passed = next(answers, True)
            evidence = {key: dict(command=f"verify {key}", result=f"result-{key}", passed=passed) for key in CHECKS}
            return int(not passed), json.dumps(dict(category="strengthen_tests", allowed=passed, checks=evidence))

        runner.sh = run
        try:
            result = runner.verify(7)
        except lead_run.Waiting:
            result = {}
        self.order = names(drive)
        return result, sum("test-writer" in name for name in self.order)

    def test_failed_premise_reopens_writers_and_resets_limit_after_decision(self):
        tmp, io = _paths.tmpdir(), CapIO()
        reasons = ["測試前提缺少暫存目錄", "測試前提缺少輸入資料"]
        result, writers = self.report_wrong(tmp, io, reasons, checks=(False, False))
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(writers, 6)
        self.assertEqual(self.order.count(BUILDER), 2)
        io.comment(7, DECISION)
        result, writers = self.report_wrong(tmp, io, ["測試前提缺少輸出目錄"])
        self.assertEqual(sum("test-writer" in name for name in self.order[:2]), 2, self.order)
        self.assertEqual(self.order[2], BUILDER)
        self.assertEqual((result, writers), ({}, 4))

    def test_tests_wrong_limit_survives_rerun_until_new_decision(self):
        tmp, io = _paths.tmpdir(), CapIO()
        reasons = ["測試前提缺少暫存目錄", "測試前提未使用實際加法"]
        self.assertEqual(self.report_wrong(tmp, io, reasons, checks=(False, True)), ({}, 6))
        result, writers = self.report_wrong(tmp, io, ["測試前提缺少輸入資料"])
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(writers, 0)
        io.comment(7, DECISION)
        self.assertEqual(self.report_wrong(tmp, io, ["測試前提缺少輸出目錄"]), ({}, 4))

    def test_same_text_allows_two_wrong_reports(self):
        reason = "測試前提缺少暫存目錄"
        result, writers = self.report_wrong(_paths.tmpdir(), CapIO(), [reason] * 3)
        self.assertEqual(self.order.count(BUILDER), 3, self.order)
        self.assertEqual(writers, 4)
        self.assertEqual(result.get("reason"), "coordinator_decision", result)

    def test_reopened_writers_discard_failed_pending_premise(self):
        tmp, io = _paths.tmpdir(), CapIO()
        result, _ = self.report_wrong(tmp, io, ["缺輸入", "缺輸出"], checks=(False, False))
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        io.comment(7, DECISION)
        result, writers = self.report_wrong(tmp, io, [], checks=(False,))
        self.assertEqual(self.order.count(BUILDER), 1, self.order)
        self.assertEqual((result, writers), ({}, 2))

    def test_verified_strengthening_counts_toward_tests_wrong_limit(self):
        reasons = ["測試前提缺少暫存目錄", "要求以真實路徑取代內部 mock"]
        self.assertEqual(self.report_wrong(_paths.tmpdir(), CapIO(), reasons), ({}, 4))
        result, writers = self.report_wrong(_paths.tmpdir(), CapIO(), [*reasons, "測試前提缺少輸入資料"])
        self.assertEqual(result.get("reason"), "coordinator_decision", result)
        self.assertEqual(writers, 4)

    def by_reviewer(self, weaken=False):
        reason = "只調整測試前提，改用實際加法，斷言不變"
        first, *rest = SPEC_FAIL["checks"]
        reviews = (ok(finding("spec", checks=[dict(first, reason="缺少空值檢查", needs_decision="none"), *rest])),
                   ok(finding("spec", [problem(reason, role="test_writer", needs_decision="none")])))
        return self.start([ok(GOOD_BUILD)], reviews, weaken), reason

    def test_premise_adjustment_at_limit_continues_only_with_unchanged_assertions(self):
        for route in (self.by_reviewer, self.by_builder):
            with self.subTest(route=route.__name__):
                result, reason = route()
                self.assert_adjusted_by_writer(result, reason, 3)
                result, reason = route(weaken=True)
                self.assertTrue(self.adjusted)
                self.assertEqual(lead_run.exit_code(result["status"]), 2, result)
                self.assertIn("needs-coordinator", self.io.held)
                self.assertEqual(names(self.drive).count(BUILDER), 2)


if __name__ == "__main__":
    unittest.main()
