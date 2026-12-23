import contextlib
import io
import json
import os
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
from test_cap_decision import BUILDER, CHAIN, CapIO, decisions, lead, lead_run, make
from test_stale_verdict import SPEC_FAIL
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

    def resume(self, push=False, interrupt=False, complete_review=False):
        self.order = []
        self.roles = []
        drive = chain_drive()
        if complete_review:
            drive.on("review-spec", ok(SPEC_FAIL))
        drive.on("test-writer", ok(dict(WROTE, red_commits=[], summary="同步分支不需新測試")))

        def dispatch(argv):
            name = val(argv, "--name")
            self.order.append(name)
            if (not complete_review and ("review-" in name or "tester" in name)) or (interrupt and name == BUILDER):
                raise Interrupted(name)
            if name == BUILDER or "test-writer" in name:
                self.roles.append(json.loads(self.identity.read_text())["role"])
            if name == BUILDER and push:
                self.io.head = "b" * 40
            return drive(argv)

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: self.io.head)
        runner.config = str(Path(self.tmp, "cfg.toml"))
        Path(runner.config).touch()
        runner.bind(self.io)
        return lead.run_issue(7, self.io, max_failures=3 if complete_review else 1)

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


GH = """
import json
import sys
from pathlib import Path

args = sys.argv[1:]
rows, fail = json.loads(Path("prs").read_text())
if args[:2] == ["auth", "token"]:
    print("stub")
elif args[:2] == ["api", "user"]:
    print("lead-acct")
elif args[:3] == ["issue", "comment", "7"]:
    with open("posted", "a") as out:
        print(json.dumps(sys.stdin.read()), file=out)
    print("https://example.test/o/r/issues/7#issuecomment-1")
elif args[:2] == ["pr", "list"]:
    state = args[args.index("--state") + 1] if "--state" in args else "open"
    limit = int(args[args.index("--limit") + 1]) if "--limit" in args else 30
    rows = [r for r in rows if state == "all" or r["state"].lower() == state]
    if fail and limit > 100:
        sys.exit("page 2 failed")
    print(json.dumps(rows[:limit]))
elif args[0] == "api" and "/pulls" in " ".join(args):
    pages = []
    for row in rows:
        if row["state"] != "OPEN" and "state=all" not in " ".join(args):
            continue
        head = {"ref": row["headRefName"]}
        if "headRefOid" in row:
            head["sha"] = row["headRefOid"]
        if not pages or len(pages[-1]) == 100:
            pages.append([])
        pages[-1].append(dict(number=row["number"], state=row["state"].lower(), head=head))
    pages = pages or [[]]
    if "--paginate" not in args:
        pages = pages[:1]
    if fail and len(pages) > 1:
        print(json.dumps(pages[0]))
        sys.exit("page 2 failed")
    if "--slurp" in args:
        print(json.dumps(pages))
    else:
        for page in pages:
            print(json.dumps(page))
else:
    sys.exit(str(args))
"""


class DecideReturnTest(unittest.TestCase):
    setUp = ReturnFixFirstTest.setUp
    resume = ReturnFixFirstTest.resume

    def pr(self, number=12, **changes):
        row = dict(number=number, state="OPEN", headRefName=f"fix/7-task-{number}",
                   headRefOid=self.io.head, body="Closes #7")
        return dict(row, **changes)

    def newer(self):
        return [self.pr(n, headRefName=f"fix/70-task-{n}", body="Closes #70") for n in range(120, 20, -1)]

    def record(self, rows, fail=False, reject=False):
        root = Path(self.tmp)
        gh = root / "gh"
        gh.write_text(f"#!{sys.executable}\n" + GH)
        gh.chmod(0o700)
        (root / "prs").write_text(json.dumps([rows, fail]))
        (root / "demo.toml").write_text('[forge]\nrepo="o/r"\n[forge.accounts]\nlead="lead-acct"\n')
        cli = Path(__file__).resolve().parents[1] / "use" / "coordinator.py"
        result = subprocess.run([sys.executable, "-I", cli, "decide", "--config", "demo.toml",
                                 "--issue", "7", "--kind", "return", "--basis", "依 rules.md:8", SYNC],
                                cwd=root, env=dict(os.environ, PATH=str(root)), text=True, capture_output=True)
        posted = root / "posted"
        if reject:
            self.assertNotEqual(result.returncode, 0, result.stdout)
            self.assertIn("error", result.stdout)
            self.assertFalse(posted.exists())
            return
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        body = json.loads(posted.read_text())
        self.io.comment(7, body)
        self.assertIsNone(lead_run.apply_decision(self.io, 7, SYNC))
        return body

    def test_return_on_second_page_fixes_before_review(self):
        body = self.record(self.newer() + [self.pr()])
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], FIX, (body, self.order))
        self.assertIn("退回對象：PR #12 @ " + "a" * 40, body)
        self.assertRegex(self.order[-1], "review-|tester")

    def test_branch_number_overrides_body_reference(self):
        body = self.record([self.pr(13, headRefName="fix/70-other"), self.pr(body="")])
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], FIX, body)
        self.assertIn("退回對象：PR #12 @ " + "a" * 40, body)

    def test_reject_second_match_on_next_page(self):
        self.record([self.pr()] + self.newer()[:99] + [self.pr(11)], reject=True)

    def test_reject_incomplete_page_sequence(self):
        self.record([self.pr()] + self.newer(), fail=True, reject=True)

    def test_reject_missing_head_on_next_page(self):
        row = self.pr()
        del row["headRefOid"]
        self.record(self.newer() + [row], reject=True)

    def test_reject_missing_number_or_branch(self):
        for field in ("number", "headRefName"):
            with self.subTest(field=field):
                self.setUp()
                self.record([self.pr(**{field: None})], reject=True)

    def test_ignore_merged_and_closed_matches(self):
        body = self.record([self.pr(14, state="MERGED"), self.pr(13, state="CLOSED"), self.pr()])
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], FIX)
        self.assertIn("退回對象：PR #12 @ " + "a" * 40, body)

    def check_mismatch(self, rows, target):
        body = self.record(rows)
        self.assertIn("退回對象：" + target, body)
        if not rows or rows[0]["number"] == 12:
            self.io.head = "c" * 40
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            with self.assertRaises(Interrupted):
                self.resume()
        self.assertEqual(self.order[:-1], [])
        self.assertRegex(self.order[-1], "review-|tester")
        text = output.getvalue()
        if rows and rows[0]["state"] == "OPEN":
            self.assertIn(rows[0]["headRefOid"], text)
            self.assertIn(f"#{rows[0]['number']}", text)
        else:
            self.assertIn(target, text)
        self.assertIn("#12", text)
        self.assertIn(self.io.head, text)

    def test_closed_pr_reports_changed_head_before_stopping(self):
        recorded = self.pr()
        self.record([recorded])
        self.io.head = "c" * 40
        self.io.pr_state = lambda issue: self.pr(state="CLOSED", headRefName=self.io.branch)
        runner, _, _ = make(self.tmp, drive=chain_drive(), io=self.io, resolved=CHAIN)
        runner.bind(self.io)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            state = runner.resume_state(7)
        self.assertEqual(state["stage"], "closed")
        self.assertEqual(state["pr"], 12)
        for head in (recorded["headRefOid"], self.io.head):
            self.assertIn(f"PR #12 @ {head}", output.getvalue())

    def run_after_target_change(self, current):
        self.record([self.pr()])
        self.io.head = "c" * 40
        self.io.pr_state = lambda issue: current and self.pr(headRefName=self.io.branch, **current)
        self.io.cleanup = lambda issue: self.io._cleaner(issue)
        output = io.StringIO()
        with contextlib.redirect_stdout(output), contextlib.redirect_stderr(output):
            try:
                status = self.resume(interrupt=True)["status"]
            except Interrupted:
                status = "dispatched"
        return status, output.getvalue()

    def test_merged_pr_reports_changed_head_before_wrapup(self):
        status, text = self.run_after_target_change({"state": "MERGED"})
        self.assertEqual((status, self.order), ("done", []))
        self.assertIn("以 merge commit 合併（PR #12）", self.io.records[-1]["body"])
        for head in ("a" * 40, "c" * 40):
            self.assertIn(f"PR #12 @ {head}", text)

    def test_missing_pr_reports_recorded_target_before_restarting(self):
        status, text = self.run_after_target_change(None)
        self.assertEqual((status, self.order), ("dispatched", [BUILDER]))
        self.assertIn("PR #12 @ " + "a" * 40, text)

    def test_changed_head_reports_both_targets(self):
        self.check_mismatch([self.pr()], "PR #12 @ " + self.io.head)

    def test_replaced_pr_reports_both_targets(self):
        self.check_mismatch([self.pr(11)], "PR #11 @ " + self.io.head)

    def test_no_open_pr_reports_new_target(self):
        self.check_mismatch([], "尚無開啟的 PR")

    def test_only_merged_pr_reports_new_target(self):
        self.check_mismatch([self.pr(state="MERGED")], "尚無開啟的 PR")

    def test_untyped_followup_keeps_latest_typed_return(self):
        self.record([self.pr()])
        self.io.comment(7, decisions.forwarded_comment("coordinator", AGAIN, "2026-12-23", "https://example.org/issues/7"))
        with self.assertRaises(Interrupted):
            self.resume(push=True)
        self.assertEqual(self.order[:-1], FIX, self.order)
        self.assertRegex(self.order[-1], "review-|tester")

    def test_untyped_followup_after_completed_review_reopens_same_head(self):
        self.record([self.pr()])
        self.assertEqual(self.resume(push=True, complete_review=True)["status"], "blocked")
        self.assertIn("i7-claude-review-spec-r2", self.order)
        self.assertEqual(self.io.head, "b" * 40)
        self.io.comment(7, decisions.forwarded_comment("coordinator", AGAIN, "2026-12-23", "https://example.org/issues/7"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, AGAIN))
        self.resume(complete_review=True)
        self.assertIn("i7-claude-review-spec-r3", self.order)

    def test_untyped_followup_resumes_interrupted_fix_at_builder(self):
        self.record([self.pr()])
        with self.assertRaises(Interrupted):
            self.resume(interrupt=True)
        self.assertEqual(self.order, FIX)
        self.io.comment(7, decisions.forwarded_comment("coordinator", AGAIN, "2026-12-23", "https://example.org/issues/7"))
        try:
            result = self.resume(push=True)
        except Interrupted:
            self.assertEqual(self.order[:-1], [BUILDER])
            self.assertRegex(self.order[-1], "review-|tester")
        else:
            self.fail(f"續跑未接續 builder，派工 {self.order}，狀態 {result['status']}，{self.io.records[-1]['body']}")


class ReviewAfterFollowupTest(unittest.TestCase):
    setUp = ReturnFixFirstTest.setUp
    resume = ReturnFixFirstTest.resume
    pr = DecideReturnTest.pr
    record = DecideReturnTest.record

    def finish_round(self, push=False, patch_id=None):
        drive = chain_drive()
        drive.on("test-writer", ok(dict(WROTE, red_commits=[], summary="同步分支不需新測試")))
        drive.on("review-spec", ok(SPEC_FAIL))

        def dispatch(argv):
            if push and val(argv, "--name") == BUILDER:
                self.io.head = "b" * 40
            return drive(argv)

        runner, _, _ = make(self.tmp, drive=dispatch, io=self.io, resolved=CHAIN,
                            patch_id_fn=lambda: patch_id or self.io.head)
        runner.config = str(Path(self.tmp, "cfg.toml"))
        Path(runner.config).touch()
        runner.bind(self.io)
        self.assertEqual(lead.run_issue(7, self.io, max_failures=3)["status"], "blocked")
        return drive.tasks

    def follow_up(self):
        self.io.comment(7, decisions.forwarded_comment("coordinator", AGAIN, "2026-12-23", "https://example.org/issues/7"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, AGAIN))

    def test_reopened_review_task_lists_untyped_followup_as_decision(self):
        self.record([self.pr()])
        self.assertIn("i7-claude-review-spec-r2", list(self.finish_round(push=True)))
        self.follow_up()
        tasks = self.finish_round()
        review = "".join(tasks.get("i7-claude-review-spec-r3", []))
        recorded = review.partition("【已記錄的決定")[2].partition("依決定審查：")[0]
        self.assertIn(AGAIN, recorded, f"派工 {list(tasks)}")

    def test_handled_return_without_target_is_not_redispatched_after_reopened_review(self):
        self.io.comment(7, decisions.coordinator_comment("return", "#898", SYNC, "2026-12-23"))
        self.assertIn("i7-claude-review-spec-r2", list(self.finish_round(push=True)))
        self.follow_up()
        reopened = list(self.finish_round())
        self.assertIn("i7-claude-review-spec-r3", reopened)
        repeated = list(self.finish_round())
        self.assertEqual([name for name in reopened + repeated if "test-writer" in name], [])
        self.assertNotIn("i7-claude-review-spec-r4", repeated)

    def reopened_state(self):
        self.io.comment(7, decisions.coordinator_comment("return", "#898", SYNC, "2026-12-23"))
        self.assertIn("i7-claude-review-spec-r2", self.finish_round(push=True))
        self.follow_up()
        self.assertIn("i7-claude-review-spec-r3", self.finish_round())
        return Path(self.tmp, "box", "lead-7.state.json")

    def test_reused_pass_keeps_dispatch_decision_after_head_change(self):
        path = self.reopened_state()
        state = json.loads(path.read_text())
        state["rounds"]["3"]["verdict"]["review"] = "pass"
        path.write_text(json.dumps(state))
        patch_id = self.io.head
        self.io.head = "c" * 40

        def merge(issue, binding):
            raise lead.lead_io.ChecksPendingError("CI 執行中")

        self.io.merge = merge
        self.assertNotIn("i7-claude-review-spec-r4", self.finish_round(patch_id=patch_id))
        rounds = json.loads(path.read_text())["rounds"]
        self.assertEqual(rounds["4"]["reused_from"], 3)
        self.assertEqual(rounds["4"]["dispatch_decision"], rounds["3"]["dispatch_decision"])
        self.assertNotEqual(rounds["4"]["dispatch_decision"], rounds["4"]["decision"])
        tasks = self.finish_round(patch_id=patch_id)
        self.assertEqual([name for name in tasks if "test-writer" in name], [])

    def test_single_stage_return_is_rereviewed_after_head_change(self):
        path = self.reopened_state()
        patch_id = self.io.head
        self.io.head = "c" * 40
        order = list(self.finish_round(patch_id=patch_id))
        self.assertIn("i7-claude-review-spec-r4", order)
        self.assertIn("i7-claude-review-standards-r4", order)
        rounds = json.loads(path.read_text())["rounds"]
        self.assertEqual(rounds["4"]["dispatch_decision"], rounds["3"]["dispatch_decision"])
        self.assertNotEqual(rounds["4"]["dispatch_decision"], rounds["4"]["decision"])
        repeated = list(self.finish_round(patch_id=patch_id))
        self.assertEqual([name for name in repeated if "test-writer" in name], [])

    def test_legacy_round_accepts_full_or_dispatch_decision(self):
        path = self.reopened_state()
        original = path.read_text()
        for field in ("dispatch_decision", "decision"):
            with self.subTest(field=field):
                state = json.loads(original)
                latest = state["rounds"]["3"]
                self.assertNotEqual(latest["decision"], latest["dispatch_decision"])
                latest["decision"] = latest[field]
                del latest["dispatch_decision"]
                path.write_text(json.dumps(state))
                tasks = self.finish_round()
                self.assertEqual([name for name in tasks if "test-writer" in name], [])

    def test_legacy_round_still_dispatches_new_return(self):
        path = self.reopened_state()
        state = json.loads(path.read_text())
        del state["rounds"]["3"]["dispatch_decision"]
        path.write_text(json.dumps(state))
        text = "請補上缺少的邊界案例。"
        self.io.comment(7, decisions.coordinator_comment("return", "#898", text, "2026-12-23"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, text))
        order = list(self.finish_round())
        self.assertEqual(order[:3], ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6", BUILDER])

    def test_second_untyped_followup_reopens_review_without_redispatching_return(self):
        self.io.comment(7, decisions.coordinator_comment("return", "#898", SYNC, "2026-12-23"))
        self.assertIn("i7-claude-review-spec-r2", list(self.finish_round(push=True)))
        self.follow_up()
        first = list(self.finish_round())
        self.assertIn("i7-claude-review-spec-r3", first)
        text = "只補 PR 留言，程式碼不變。"
        self.io.comment(7, decisions.forwarded_comment("coordinator", text, "2026-12-23", "https://example.org/issues/7"))
        self.assertIsNone(lead_run.apply_decision(self.io, 7, text))
        second = list(self.finish_round())
        self.assertEqual([name for name in first + second if "test-writer" in name], [])
        self.assertIn("i7-claude-review-spec-r4", second)
