import json
import os
import unittest

import _paths  # noqa: F401
import commit_tdd  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
from test_lead import FakeIO as LeadFakeIO  # noqa: E402
from test_lead_run import GOOD_BODY, GOOD_BUILD, RESOLVED, FakeDrive, FakeIO, finding, make, ok  # noqa: E402

CHAIN = json.loads(json.dumps(RESOLVED))
CHAIN["accounts"].update(test_writer="tw-acct", acceptance="acc-acct")
CHAIN["chain"] = {"test_writers": ["codex", "claude"], "acceptance": "claude", "code_review": "codex",
                  "final_review": "claude"}
WROTE = {"status": "done", "summary": "已提交紅燈", "blockers": [], "red_commits": ["a1b2c3d"], "approvals": []}


def names(drive):
    return [c[c.index("--name") + 1] for c in drive.calls]


def val(argv, flag):
    return argv[argv.index(flag) + 1] if flag in argv else None


def chain_drive(builder=None):
    d = FakeDrive()
    d.on("test-writer", ok(WROTE))
    d.on("builder", *(builder or [ok(GOOD_BUILD)]))
    d.on("review-spec", ok(finding("spec")))
    d.on("review-standards", ok(finding("standards")))
    d.on("tester", ok(finding("tester")))
    return d


class WriterStageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def run_chain(self, drive=None, resolved=CHAIN):
        r, d, _ = make(self.tmp, drive=drive or chain_drive(), resolved=resolved)
        recs = []
        orig = commit_tdd.write_record

        def spy(*a, **kw):
            recs.append((a[2], kw.get("role")))
            return orig(*a, **kw)
        commit_tdd.write_record = spy
        try:
            r.config = os.path.join(self.tmp, "cfg.toml")
            res = r.verify(7)
        finally:
            commit_tdd.write_record = orig
        return r, d, res, recs

    def test_writers_run_in_order_before_the_builder(self):
        _, d, res, _ = self.run_chain()
        self.assertEqual(res["review"], "pass")
        self.assertEqual(names(d)[:3], ["i7-codex-test-writer", "i7-claude-test-writer-r2", "i7-codex-builder"])

    def test_each_writer_is_a_fresh_agent_with_its_own_pane_and_account(self):
        _, d, _, _ = self.run_chain()
        w = [c for c in d.calls if "test-writer" in val(c, "--name")]
        self.assertEqual(len({val(c, "--name") for c in w}), 2)
        self.assertEqual([val(c, "--kind") for c in w], ["codex", "claude"])
        self.assertEqual({val(c, "--gh-user") for c in w}, {"tw-acct"})
        self.assertEqual({val(c, "--role") for c in w}, {"tester"})
        self.assertEqual([val(c, "--instance") for c in w], ["2", "3"])
        self.assertEqual({val(c, "--git-name") for c in w}, {"tw-acct"})
        self.assertTrue(all(val(c, "--cwd").endswith("worktree/7/demo") for c in w))

    def test_identity_record_names_the_role_before_each_stage(self):
        _, _, _, recs = self.run_chain()
        self.assertEqual(recs, [("tw-acct", "test_writer"), ("tw-acct", "test_writer"), ("bld", "builder")])

    def test_later_writers_confirm_the_previous_tests(self):
        _, d, _, _ = self.run_chain()
        first, second = d.tasks["i7-codex-test-writer"][0], d.tasks["i7-claude-test-writer-r2"][0]
        self.assertIn("Test seams", first)
        self.assertIn("確認前一位", second)
        self.assertIn("紅燈", second)

    def test_successor_can_correct_tests_with_accountable_premise(self):
        _, drive, _, _ = self.run_chain()
        task = drive.tasks["i7-claude-test-writer-r2"][0]
        self.assertNotIn("不修改或刪除前一位的測試", task)
        self.assertNotIn("只接受紅燈主旨", task)
        instructions = task.split("確認前一位", 1)[-1].split("【本機附錄", 1)[0]
        self.assertRegex(instructions, r"有誤|錯誤|不正確")
        self.assertIn("重複", instructions)
        self.assertRegex(instructions, r"(?:不經|未經|違反|未走|不符|繞過|未依|未透過|未遵守).{0,12}Test seams")
        self.assertRegex(instructions, r"可.{0,12}(?:修改|改寫|修正).{0,8}刪除")
        self.assertRegex(instructions, r"正確.{0,12}(?:不得|不可|禁止|不能).{0,6}改")
        self.assertRegex(instructions, r"premise.{0,60}原因")
        self.assertIn("依據", instructions)
        self.assertRegex(instructions, r"(?:哪|其他|替代|接替|何項).{0,16}測試.{0,12}(?:涵蓋|覆蓋)")
        self.assertRegex(instructions, r"或.{0,25}不.{0,10}驗收標準")
        self.assertRegex(instructions, r"(?:未決|尚未|未定|未確認|未明).{0,35}才.{0,6}上報")

    def test_writer_blocked_stops_before_the_builder(self):
        d = chain_drive()
        d.on("test-writer", ok(dict(WROTE, status="blocked_real", blockers=["seam 不清楚"])))
        _, d, res, _ = self.run_chain(drive=d)
        self.assertIn("seam 不清楚", res["blocker"])
        self.assertNotIn("i7-codex-builder", names(d))

    def test_without_test_writer_account_the_builder_starts_first(self):
        legacy = json.loads(json.dumps(CHAIN))
        del legacy["accounts"]["test_writer"]
        _, d, _, _ = self.run_chain(resolved=legacy)
        self.assertEqual(names(d)[0], "i7-codex-builder")


class TestsWrongTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def wrong(self, decision="none"):
        return ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision=decision, blockers=["test_a 的預期值與 issue 不符"]))

    def test_builder_reporting_tests_wrong_goes_back_to_fresh_writers(self):
        d = chain_drive(builder=[self.wrong(), ok(GOOD_BUILD)])
        r, d, _ = make(self.tmp, drive=d, resolved=CHAIN)
        res = r.verify(7)
        self.assertEqual(res["review"], "pass")
        self.assertEqual(names(d)[:6], ["i7-codex-test-writer", "i7-claude-test-writer-r2", "i7-codex-builder",
                                        "i7-codex-test-writer-r3", "i7-claude-test-writer-r4", "i7-codex-builder"])
        self.assertIn("test_a 的預期值與 issue 不符", d.tasks["i7-codex-test-writer-r3"][0])
        first, second = d.tasks["i7-codex-builder"]
        self.assertNotEqual(first, second)

    def test_feedback_writer_accounts_for_adjusted_tests_in_premise(self):
        drive = chain_drive(builder=[self.wrong(), ok(GOOD_BUILD)])
        runner, drive, _ = make(self.tmp, drive=drive, resolved=CHAIN)
        runner.verify(7)
        task = drive.tasks["i7-codex-test-writer-r3"][0]
        self.assertIn("寫測試的 tester（第 1 位）", task)
        instructions = task.split("寫測試的 tester（第 1 位）", 1)[1].split("【本機附錄", 1)[0]
        self.assertRegex(instructions, r"premise.{0,60}原因")
        self.assertIn("依據", instructions)
        self.assertRegex(instructions, r"(?:哪|其他|替代|接替|何項).{0,16}測試.{0,12}(?:涵蓋|覆蓋)")
        self.assertRegex(instructions, r"或.{0,25}不.{0,10}驗收標準")

    def test_second_tests_wrong_reports_root_cause(self):
        drive = chain_drive(builder=[self.wrong(), self.wrong("permission")])
        runner, _, _ = make(self.tmp, drive=drive, resolved=CHAIN)
        result = runner.verify(7)
        self.assertEqual(result["reason"], "coordinator_decision")
        self.assertRegex(result["blocker"], r"(?im)^#{2,3}[ \t]+root cause[ \t]*\n\s*(?!#)\S")

    def test_second_tests_wrong_stops_for_the_coordinator(self):
        d = chain_drive(builder=[self.wrong(), self.wrong("permission")])
        r, d, _ = make(self.tmp, drive=d, resolved=CHAIN)
        res = r.verify(7)
        self.assertEqual(res["reason"], "coordinator_decision")
        self.assertIn("test_a 的預期值與 issue 不符", res["blocker"])
        self.assertEqual(len([n for n in names(d) if "test-writer" in n]), 4)


class ReviewReturnTest(unittest.TestCase):
    def review(self, second):
        sha = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
        commit = {"sha": sha, "subject": "docs(x): 說明（#7）", "body": "",
                  "author_email": CHAIN["accounts"]["builder"] + "@users.noreply.github.com",
                  "files": [{"path": "docs/a.md", "additions": 1, "deletions": 0}]}
        source = FakeIO()
        source.snap = dict(source.snap, commits=[commit])
        drive = chain_drive()

        def rejected(problem):
            item = {"file": "x.py", "issue": problem, "fix": "修正輸入檢查", "severity": "blocker",
                    "repro": {"command": "python3 -I x.py", "output": "AssertionError", "sha": sha[:7]}}
            return ok(finding("spec", [item]))

        drive.on("review-spec", rejected("空輸入崩潰"), rejected(second), ok(finding("spec")))
        return self.run_reviews(drive, source)

    def run_reviews(self, drive, source):
        runner, _, _ = make(_paths.tmpdir(), drive=drive, io=source, resolved=CHAIN)
        io = LeadFakeIO([])
        io.verify = runner.verify
        io.fix = runner.fix
        result = lead.run_issue(7, io)
        return result["status"], io.comments[-1], sum("review-spec" in name for name in names(drive))

    def test_second_return_of_same_review_problem_reports_root_cause(self):
        status, report, rounds = self.review("負數未拒絕")
        self.assertEqual((status, rounds), ("done", 3), report)
        status, report, rounds = self.review("空輸入崩潰")
        self.assertEqual((status, rounds), ("blocked", 2))
        self.assertRegex(report, r"(?im)^#{2,3}[ \t]+root cause[ \t]*\n\s*(?!#)\S")
        self.assertIn("空輸入崩潰", report)

    def test_second_identical_requirements_failure_reports_root_cause(self):
        def rejected(reason):
            checks = [dict(check) for check in finding("spec")["checks"]]
            next(c for c in checks if c["id"] == "requirements_met").update({"pass": False, "reason": reason})
            return ok(finding("spec", checks=checks))

        def review(second):
            drive = chain_drive()
            drive.on("review-spec", rejected("缺少輸入驗證"), rejected(second), ok(finding("spec")))
            return self.run_reviews(drive, FakeIO())

        status, report, rounds = review("缺少錯誤訊息")
        self.assertEqual((status, rounds), ("done", 3), report)
        status, report, rounds = review("缺少輸入驗證")
        self.assertEqual((status, rounds), ("blocked", 2), report)
        self.assertRegex(report, r"(?im)^#{2,3}[ \t]+root cause[ \t]*\n\s*(?!#)\S")
        self.assertIn("缺少輸入驗證", report)


class RecordsIO(FakeIO):
    def __init__(self):
        super().__init__()
        self.records = []

    def issue_comment_records(self, issue):
        return [dict(r) for r in self.records]


DECISION = ("coordinator 決定（2026-12-08）\n\n決定：寫測試的 tester 補經 verify CLI 的正向案例\n\n"
            "[decision:coordinator-0b75151e9c]\n")


class DecisionAfterTestsWrongTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.io = RecordsIO()

    def wrong(self, decision="none"):
        return ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision=decision, blockers=["缺 CLI 正向案例"]))

    def run_once(self, builder):
        r, d, _ = make(self.tmp, drive=chain_drive(builder=builder), resolved=CHAIN, io=self.io)
        return r.verify(7), d

    def writers(self, d):
        return [n for n in names(d) if "test-writer" in n]

    def test_new_decision_after_the_tests_wrong_escalation_reopens_the_writers_with_the_decision(self):
        res, _ = self.run_once([self.wrong(), self.wrong("permission")])
        self.assertEqual(res["reason"], "coordinator_decision")
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        res, d = self.run_once([ok(GOOD_BUILD)])
        self.assertEqual(res["review"], "pass")
        self.assertEqual(self.writers(d), ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6"])
        self.assertLess(names(d).index("i7-claude-test-writer-r6"), names(d).index("i7-codex-builder"))
        self.assertIn("補經 verify CLI 的正向案例", d.tasks["i7-codex-test-writer-r5"][0])
        self.assertIn("缺 CLI 正向案例", d.tasks["i7-codex-test-writer-r5"][0])

    def test_builder_task_after_reopen_states_tests_wrong_limit(self):
        self.run_once([self.wrong(), self.wrong("permission")])
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        _, d = self.run_once([ok(GOOD_BUILD)])
        task = d.tasks["i7-codex-builder"][0]
        self.assertIn("第三次一律上報", task)
        self.assertNotIn("仍認為有誤就再回報 tests_wrong，lead 會上報", task)

    def test_second_cycle_builder_task_includes_decision_field_and_limit(self):
        _, d = self.run_once([self.wrong(), ok(GOOD_BUILD)])
        task = d.tasks["i7-codex-builder"][1]
        self.assertIn("needs_decision", task)
        self.assertIn("第三次一律上報", task)

    def test_first_denied_report_reopens_writers_after_the_decision(self):
        res, d = self.run_once([self.wrong("permission")])
        self.assertEqual(res["reason"], "coordinator_decision")
        self.assertEqual(len(self.writers(d)), 2)
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        res, d = self.run_once([ok(GOOD_BUILD)])
        self.assertEqual(res.get("review"), "pass", res)
        self.assertEqual(names(d)[:3], ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4", "i7-codex-builder"])

    def test_builder_tasks_do_not_condition_limit_on_cause(self):
        _, second = self.run_once([self.wrong(), self.wrong("permission")])
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        _, reopened = self.run_once([ok(GOOD_BUILD)])
        for task in (second.tasks["i7-codex-builder"][1], reopened.tasks["i7-codex-builder"][0]):
            for outdated in ("新原因", "若同一原因", "若同一問題持續發生", "第二次才上報"):
                with self.subTest(outdated=outdated):
                    self.assertNotIn(outdated, task.split("【本機附錄")[0])

    def test_strike_count_restarts_after_the_decision(self):
        self.run_once([self.wrong(), self.wrong("permission")])
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        res, d = self.run_once([self.wrong(), ok(GOOD_BUILD)])
        self.assertEqual(res.get("review"), "pass", res)
        self.assertEqual(self.writers(d), ["i7-codex-test-writer-r5", "i7-claude-test-writer-r6",
                                           "i7-codex-test-writer-r7", "i7-claude-test-writer-r8"])

    def test_second_tests_wrong_after_the_decision_escalates_again(self):
        self.run_once([self.wrong(), self.wrong("permission")])
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        res, d = self.run_once([self.wrong(), self.wrong("permission")])
        self.assertEqual(res.get("reason"), "coordinator_decision", res)
        self.assertEqual(len(self.writers(d)), 4)

    def test_bypass_rerun_without_a_new_decision_still_escalates(self):
        self.run_once([self.wrong(), self.wrong("permission")])
        res, d = self.run_once([self.wrong()])
        self.assertEqual(res["reason"], "coordinator_decision")
        self.assertEqual(self.writers(d), [])

    def test_bypass_untrusted_decision_does_not_reopen_the_writers(self):
        self.run_once([self.wrong(), self.wrong("permission")])
        self.io.records.append({"author": "bld", "body": DECISION})
        res, d = self.run_once([self.wrong()])
        self.assertEqual(res["reason"], "coordinator_decision")
        self.assertEqual(self.writers(d), [])

    def test_decision_without_a_tests_wrong_escalation_goes_to_the_builder_only(self):
        blocked = ok(dict(GOOD_BUILD, status="blocked_real", pr="", blockers=["政策未涵蓋"]))
        res, _ = self.run_once([blocked])
        self.assertEqual(res["reason"], "unrecoverable")
        self.io.records.append({"author": "lead-acct", "body": DECISION})
        res, d = self.run_once([ok(GOOD_BUILD)])
        self.assertEqual(res["review"], "pass")
        self.assertEqual(self.writers(d), [])
        self.assertIn("補經 verify CLI 的正向案例", d.tasks["i7-codex-builder"][0])


class RerunTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def runner(self, drive):
        r, d, _ = make(self.tmp, drive=drive, resolved=CHAIN)
        r.config = os.path.join(self.tmp, "cfg.toml")
        return r, d

    def verify_with_spy(self, r):
        recs = []
        orig = commit_tdd.write_record

        def spy(*a, **kw):
            recs.append((a[2], kw.get("role")))
            return orig(*a, **kw)
        commit_tdd.write_record = spy
        try:
            try:
                r.verify(7)
            except lead_run.Waiting:
                pass
        finally:
            commit_tdd.write_record = orig
        return recs

    def test_rerun_while_the_builder_runs_never_rewrites_the_test_writer_record(self):
        running = (5, {"status": "running", "agent_status": "working"})
        self.verify_with_spy(self.runner(chain_drive(builder=[running]))[0])
        r, d = self.runner(chain_drive(builder=[running]))
        recs = self.verify_with_spy(r)
        self.assertEqual(recs, [("bld", "builder")])
        self.assertEqual([n for n in names(d) if "test-writer" in n], [])

    def test_rerun_after_tests_wrong_resumes_the_second_cycle_builder_task(self):
        running = (5, {"status": "running", "agent_status": "working"})
        wrong = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["test_a 預期值錯"]))
        r1, d1 = self.runner(chain_drive(builder=[wrong, running]))
        self.verify_with_spy(r1)
        r2, d2 = self.runner(chain_drive(builder=[running]))
        self.verify_with_spy(r2)
        self.assertEqual([n for n in names(d2) if "test-writer" in n], [])
        self.assertEqual(d2.tasks["i7-codex-builder"][0], d1.tasks["i7-codex-builder"][1])

    def test_rerun_after_an_interrupted_second_writer_cycle_resumes_that_cycle(self):
        running = (5, {"status": "running", "agent_status": "working"})
        wrong = ok(dict(GOOD_BUILD, status="tests_wrong", pr="", needs_decision="none", blockers=["缺 CLI 正向案例"]))
        d1 = FakeDrive()
        d1.on("test-writer-r3", running)
        d1.on("test-writer", ok(WROTE))
        d1.on("builder", wrong)
        r1, _ = self.runner(d1)
        self.verify_with_spy(r1)
        r2, d2 = self.runner(chain_drive(builder=[running]))
        self.verify_with_spy(r2)
        self.assertEqual([n for n in names(d2) if "test-writer" in n],
                         ["i7-codex-test-writer-r3", "i7-claude-test-writer-r4"])
        self.assertEqual(d2.tasks["i7-codex-test-writer-r3"][0], d1.tasks["i7-codex-test-writer-r3"][0])
        self.assertIn("缺 CLI 正向案例", d2.tasks["i7-codex-test-writer-r3"][0])


class AcceptanceTesterTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def resolved(self, cli="agy", account=True):
        res = json.loads(json.dumps(CHAIN))
        res["chain"]["acceptance"] = cli
        if not account:
            del res["accounts"]["acceptance"]
        return res

    def test_acceptance_tester_runs_after_green_with_the_acceptance_agent_and_account(self):
        r, d, _ = make(self.tmp, drive=chain_drive(), resolved=self.resolved())
        res = r.verify(7)
        self.assertEqual(res["review"], "pass")
        n = names(d)
        self.assertIn("i7-agy-tester", n)
        self.assertGreater(n.index("i7-agy-tester"), n.index("i7-codex-builder"))
        call = next(c for c in d.calls if val(c, "--name") == "i7-agy-tester")
        self.assertEqual((val(call, "--kind"), val(call, "--gh-user")), ("agy", "acc-acct"))
        self.assertIn("帳號 acc-acct", d.tasks["i7-agy-tester"][0])

    def test_without_acceptance_account_the_tester_account_is_used(self):
        r, d, _ = make(self.tmp, drive=chain_drive(), resolved=self.resolved(account=False))
        r.verify(7)
        call = next(c for c in d.calls if val(c, "--name") == "i7-agy-tester")
        self.assertEqual(val(call, "--gh-user"), "tst")


def built_snap(red_author):
    red_msg = "指令：\n  python3 -I -m unittest discover -s tests\n\n失敗輸出摘要：\n  FAIL: test_new\n\n為何因預期原因失敗：\n  尚未實作\n\n對應 seam：x\n"
    green_msg = "指令：\n  t\n\n通過輸出：\n  OK\n\nRed: " + "a" * 40 + "\n"
    return {"title": "t", "body": GOOD_BODY, "comments": [], "diff": "",
            "files": [{"path": "src/a.py", "additions": 1, "deletions": 0}],
            "commits": [{"sha": "a" * 40, "subject": "test(x): red — 新行為（#7）", "body": red_msg,
                         "author_email": f"9+{red_author}@users.noreply.github.com",
                         "files": [{"path": "tests/test_a.py", "additions": 1, "deletions": 0}]},
                        {"sha": "b" * 40, "subject": "feat(x): 新行為（#7）", "body": green_msg,
                         "author_email": "8+bld@users.noreply.github.com",
                         "files": [{"path": "src/a.py", "additions": 1, "deletions": 0}]}]}


class ChainGateTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def test_red_committed_by_the_builder_is_returned_by_the_pr_gate(self):
        r, _, _ = make(self.tmp, drive=chain_drive(), resolved=CHAIN, io=FakeIO(snap=built_snap("bld")))
        res = r.verify(7)
        self.assertFalse(res["gates_ok"])
        self.assertIn("red_by_test_writer", res["feedback"])

    def test_red_committed_by_the_test_writer_passes_the_role_gates(self):
        r, _, _ = make(self.tmp, drive=chain_drive(), resolved=CHAIN, io=FakeIO(snap=built_snap("tw-acct")))
        res = r.verify(7)
        self.assertNotIn("red_by_test_writer", res.get("feedback", ""))
        self.assertNotIn("builder_no_red_test_change", res.get("feedback", ""))
        self.assertNotIn("red_tests_only", res.get("feedback", ""))


class BuilderTaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def task(self, resolved=CHAIN):
        r, _, _ = make(self.tmp, resolved=resolved)
        return r.build_task()

    def test_chain_builder_starts_from_green_and_never_touches_the_red_tests(self):
        t = self.task()
        self.assertIn("不得修改紅燈 commit 的測試檔", t)
        self.assertIn("Red:", t)
        self.assertIn("（REFACTOR）", t)
        self.assertIn("tests_wrong", t)
        self.assertNotIn("每個行為先寫會失敗的測試並 commit", t)
        self.assertNotIn("先寫一個會失敗的測試", t)

    def test_chain_builder_may_list_several_reds_in_one_green(self):
        t = self.task()
        self.assertIn("一個綠燈 commit 可帶多行 Red:", t)
        self.assertIn("每個紅燈 commit 至少被一個綠燈", t)

    def test_builder_schema_accepts_tests_wrong(self):
        self.assertIn("tests_wrong", lead_run.BUILD_SCHEMA["properties"]["status"]["enum"])

    def test_legacy_builder_task_is_unchanged(self):
        legacy = json.loads(json.dumps(CHAIN))
        del legacy["accounts"]["test_writer"]
        t = self.task(legacy)
        self.assertIn("每個行為先寫會失敗的測試並 commit", t)
        self.assertNotIn("tests_wrong", t)


class StandardsTaskTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def task(self, resolved):
        r, _, _ = make(self.tmp, resolved=resolved)
        r.ctx["round"] = 1
        return r.review_task("standards", 12)

    def test_chain_standards_review_reads_slice_pairs_as_one_red_one_green(self):
        t = self.task(CHAIN)
        self.assertIn("紅燈 commit 由寫測試的 tester 集中在前", t)
        self.assertIn("slice_pairs", t)

    def test_chain_standards_review_lets_one_green_cover_several_reds(self):
        t = self.task(CHAIN)
        self.assertIn("一個綠燈 commit 可帶多行 Red:", t)
        self.assertIn("每個紅燈 commit 至少被一個綠燈", t)
        self.assertNotIn("恰有一個紅燈 commit 與一個 Red: 指向它的綠燈 commit", t)

    def test_legacy_standards_review_is_unchanged(self):
        legacy = json.loads(json.dumps(CHAIN))
        del legacy["accounts"]["test_writer"]
        self.assertNotIn("紅燈 commit 由寫測試的 tester 集中在前", self.task(legacy))


class MainChainSwitchTest(unittest.TestCase):
    def go(self, extra_account):
        import contextlib
        import io as _io
        from init_helpers import complete_marker
        tmp = _paths.tmpdir()
        p = os.path.join(tmp, "c.toml")
        with open(p, "w", encoding="utf-8") as f:
            f.write('[roles]\ncoding="codex"\nsupervise="claude"\nreview="claude"\ntriage="claude"\nresearch="agy"\n'
                    '[workspace]\ndefault_branch="main"\n[forge]\nrepo="o/r"\n[forge.accounts]\nadmin="adm"\n'
                    'lead="lead-acct"\nbuilder="bld"\nacceptance="acc"\nfinal_reviewer="fin"\nreviewer="rev"\n' + extra_account)
        out, err = _io.StringIO(), _io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", p, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                                "--dry-run"])
        return rc, json.loads(out.getvalue().splitlines()[0]), err.getvalue()

    def test_without_test_writer_account_lead_run_refuses_even_a_dry_run(self):
        rc, res, _ = self.go("")
        self.assertEqual(rc, 1)
        self.assertNotIn("steps", res)
        self.assertIn("[forge.accounts] test_writer", res["error"])
        self.assertIn("#428", res["error"])

    def test_with_test_writer_account_the_plan_starts_with_the_writers(self):
        rc, plan, _ = self.go('test_writer="tw-acct"\n')
        self.assertEqual(rc, 0)
        self.assertTrue(plan["red_by_test_writer"])
        self.assertEqual(plan["steps"][0]["name"], "i7-codex-test-writer")


if __name__ == "__main__":
    unittest.main()
