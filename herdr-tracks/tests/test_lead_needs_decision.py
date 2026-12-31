import json
import unittest
from unittest.mock import patch

import _paths
import lead
import lead_run
import test_lead_local_decisions as local
import test_lead_local_premise as premise
from test_red_by_tester_gates import G, R, green, red, snap
from test_cap_decision import BUILDER
from test_lead_run import GOOD_BUILD, PASS_CHECKS, SNAP, finding, make, ok
from test_lead_run_sync_limit import BehindIO
from test_red_by_tester_chain import CHAIN, WROTE, chain_drive, names, val
from test_review_handoff_gate import GOOD, cmt
from test_review_writer_rounds import SHA, problem
from test_two_stage_review import FINAL_PASS, TWO

MEANINGS = {"scope": "範圍", "acceptance": "驗收標準", "permission": "權限", "irreversible": "不可還原", "rule": "規則"}
VALUES = {"none", "seam", *MEANINGS}
PLAIN = "輸出少一欄"
FIRST = finding("spec", [problem("缺少空值檢查", needs_decision="none")])


def failed_check(reason, findings=(), **fields):
    first, *rest = PASS_CHECKS["spec"]
    return finding("spec", findings, checks=[{**first, "pass": False, "reason": reason, **fields}, *rest])


class NeedsDecisionTest(unittest.TestCase):
    def run_lead(self, *reviews, resolved=CHAIN, builds=(GOOD_BUILD,), finals=(), writers=(WROTE,), acceptance=()):
        self.io = BehindIO()
        self.io.conflicts = 0
        self.io.snap = dict(SNAP, comments=[], commits=[dict(sha=SHA, subject="docs(x): 說明（#7）", body="",
                                                author_email="bld@users.noreply.github.com",
                                                files=[dict(path="docs/a.md", additions=1, deletions=0)])])
        self.drive = chain_drive([ok(b) for b in builds])
        self.drive.on("test-writer", *[ok(w) for w in writers])
        self.drive.on("review-spec", *[ok(r) for r in reviews], ok(finding("spec")))
        self.drive.on("review-final", *[ok(f) for f in finals], ok(FINAL_PASS))
        self.drive.on("tester", *[ok(r) for r in acceptance], ok(finding("tester")))
        self.schemas = {}
        heads = iter("bcdef0123456789")

        def dispatch(argv):
            response = self.drive(argv)
            name = val(argv, "--name")
            with open(val(argv, "--schema-file"), encoding="utf-8") as f:
                self.schemas[name] = json.load(f)
            if name == BUILDER:
                self.io.head = next(heads) * 40
            if "review-final" in name:
                comments = self.io.snap["comments"]
                task = f"final-r{len(comments) + 1}"
                comments.append(cmt(dict(GOOD, head_sha=self.io.head, task_hash=task),
                                    author="fin-acct", prose=f"## {task} 最後把關"))
            return response

        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=self.io, resolved=resolved,
                            patch_id_fn=lambda: self.io.head)
        runner.bind(self.io)
        return lead_run.exit_code(lead.run_issue(7, self.io, max_failures=1)["status"])

    def fixes(self, reason):
        return sum(reason in task for task in self.drive.tasks.get(BUILDER, []))

    def assert_escalated(self, code, listed, reason=PLAIN):
        self.assertEqual(self.fixes(reason), 0)
        self.assertEqual(code, 2)
        self.assertRegex(self.io.issue_comments(7)[-1], rf"(?a:\b{listed}\b)")

    def test_plain_wording_still_escalates_by_value(self):
        for value in MEANINGS:
            with self.subTest(value=value):
                code = self.run_lead(FIRST, finding("spec", [problem(PLAIN, needs_decision=value)]))
                self.assert_escalated(code, value)

    def test_failed_check_marked_none_continues(self):
        reason = "應調整迴圈範圍"
        minor = dict(problem("標題錯字", needs_decision="scope"), severity="minor")
        code = self.run_lead(FIRST, failed_check(reason, [minor], needs_decision="none"))
        self.assertEqual(code, 0)
        self.assertEqual(self.fixes(reason), 1)
        self.assertEqual(self.io.held, set())

    def test_failed_check_needing_decision_escalates(self):
        for fields, listed in (({}, "needs_decision"), ({"needs_decision": "scope"}, "scope")):
            with self.subTest(listed=listed):
                self.assert_escalated(self.run_lead(FIRST, failed_check(PLAIN, **fields)), listed)

    def test_final_fix_without_decision_escalates(self):
        fixes = dict(FINAL_PASS, verdict="fixes", fixes=[PLAIN])
        self.assert_escalated(self.run_lead(FIRST, resolved=TWO, finals=[fixes]), "needs_decision")

    def test_final_fix_decision_controls_dispatch(self):
        for values in (("none",), ("scope",), ("none", "scope")):
            with self.subTest(values=values):
                items = [dict(issue=reason, needs_decision=value)
                         for reason, value in zip((PLAIN, "標題錯字"), values)]
                fixes = dict(FINAL_PASS, verdict="fixes", fixes=items)
                code = self.run_lead(FIRST, resolved=TWO, finals=[fixes])
                if values == ("none",):
                    self.assertEqual(code, 0)
                    self.assertEqual(self.fixes(PLAIN), 1)
                else:
                    self.assert_escalated(code, "scope")

    def test_blank_final_fix_does_not_shift_decision(self):
        items = [dict(issue="  ", needs_decision="scope"), dict(issue=PLAIN, needs_decision="none")]
        fixes = dict(FINAL_PASS, verdict="fixes", fixes=items)
        code = self.run_lead(FIRST, resolved=TWO, finals=[fixes])
        self.assertEqual(code, 0, self.io.issue_comments(7)[-1])
        self.assertEqual(self.fixes(PLAIN), 1)


    def test_all_blank_final_fixes_escalate_summary_without_decision(self):
        items = [dict(issue="  ", needs_decision="none"), dict(issue="\t", needs_decision="none")]
        fixes = dict(verdict="fixes", summary=PLAIN, fixes=items)
        code = self.run_lead(FIRST, resolved=TWO, finals=[fixes])
        self.assertEqual(code, 2)
        self.assertEqual(self.fixes(PLAIN), 0)
        self.assertIn(f"{PLAIN}（needs_decision=缺少欄位）", self.io.issue_comments(7)[-1])


    def test_final_suite_failure_marked_none_continues(self):
        reason = "full-suite 失敗 (exit 1)"
        fixes = dict(FINAL_PASS, verdict="fixes", fixes=[dict(issue=reason, needs_decision="none")])
        code = self.run_lead(FIRST, resolved=TWO, finals=[fixes])
        self.assertEqual(code, 0)
        self.assertEqual(self.fixes(reason), 1)
        self.assertEqual(self.io.held, set())

    def run_with_failed_suite(self, resolved, bad_heads, checks=None, reviews=(FIRST,)):
        def statuses(io, *args):
            bad = any(f"commits/{head * 40}/statuses" in str(arg) for arg in args for head in bad_heads)
            return json.dumps([[dict(context="full-suite", state="failure" if bad else "success",
                                     creator={"login": login}, description=f"test --all (exit {int(bad)}) tests=1")
                                for login in ("tst", "acc-acct", "fin-acct")]])

        seconds, original = iter(range(1, 9)), make

        def connect(tmp, **kw):
            runner, drive, cmds = original(tmp, **kw)
            shell = runner.sh
            if checks and "replay" in checks.values():
                self.io.snap = dict(snap([red(), green("bld")]),
                                    body=SNAP["body"].replace("無行為變更", f"| {R} | {G} |"))

            def run(argv, **options):
                if checks:
                    head = self.io.head[0]
                    failure = checks.get(head)
                    if "--replay" in argv and failure == "replay":
                        return 1, f"紅綠重跑失敗 test_{head}"
                    if "--name-only" in argv and failure == "related":
                        return 0, "tests/test_demo.py\0"
                    if "unittest" in argv and failure == "related":
                        return 1, f"FAIL: test_{head}"
                    if any(str(arg).endswith("full_suite.py") for arg in argv):
                        if failure == "assert":
                            return 1, f"FAILED tests/test_demo.py::test_value[one] - assert {ord(head)} == 0"
                        return 1, f"FAILED tests/test_demo.py::test_{head} - assert {ord(head)} == 0"
                if any(str(arg).endswith("full_suite.py") for arg in argv):
                    return 1, f"FAIL: test_demo (test_x.DemoTest)\nRan 3 tests in {next(seconds)}.120s\nFAILED (failures=1)"
                return shell(argv, **options)

            runner.sh = run
            return runner, drive, cmds

        with patch.object(BehindIO, "gh", statuses), patch(f"{__name__}.make", connect):
            return self.run_lead(*reviews, resolved=resolved)

    def test_dispatch_limits_by_source(self):
        rows = (("permission", 0), ("missing", 0), ("review", 1), ("tester", 1), ("final", 1),
                ("assert/assert", 1), ("suite/suite", 1), ("related/suite", 1), ("replay/related", 1),
                ("suite/replay", 1), ("tests_wrong", 2), ("sync", 1), ("handoff", 1))
        reasons = ("輸出少一欄", "標題錯字", "輸入順序錯誤")
        for source, limit in rows:
            for count in range(max(1, limit), limit + 2):
                with self.subTest(source=source, count=count):
                    expected = 2 if count > limit else 0
                    if source in ("sync", "handoff"):
                        case = local.LocalDecisionTest()
                        if source == "sync":
                            merge = BehindIO.merge

                            def varying_conflict(io, issue, binding):
                                with patch("test_lead_run_sync_limit.CONFLICT", f"{local.CONFLICT}，第 {io.conflicts} 批"):
                                    return merge(io, issue, binding)

                            with patch.object(BehindIO, "merge", varying_conflict):
                                result, attempts = case.run_sync(count + 1)
                            self.assertEqual(attempts, 2)
                        else:
                            redo = dict(local.BAD, next=reasons[1]) if count == 2 else None
                            result, attempts = case.run_format(redone=redo)
                            self.assertEqual(attempts, [True])
                        code, io = lead_run.exit_code(result["status"]), case.io
                    elif source == "tests_wrong":
                        case = premise.LocalPremiseTest()
                        self.addCleanup(case.doCleanups)
                        builds = [ok(dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[r],
                                          needs_decision="none")) for r in reasons[:count]]
                        result = case.start([*builds, ok(GOOD_BUILD)])
                        code, io = lead_run.exit_code(result["status"]), case.io
                        self.assertEqual(names(case.drive).count(BUILDER), 3)
                        self.assertEqual(sum("test-writer" in n for n in names(case.drive)), 6)
                    else:
                        if not limit:
                            fields = {} if source == "missing" else {"needs_decision": source}
                            code = self.run_lead(FIRST, failed_check(PLAIN, **fields))
                            self.assert_escalated(code, "needs_decision" if not fields else source)
                        elif source == "review":
                            items = [failed_check(r, needs_decision="none") for r in reasons[:count]]
                            code = self.run_lead(FIRST, *items)
                        elif source == "tester":
                            items = [finding("tester", [problem(r, needs_decision="none")]) for r in reasons[:count]]
                            code = self.run_lead(FIRST, acceptance=[finding("tester"), *items])
                        elif source == "final":
                            fixes = [dict(FINAL_PASS, verdict="fixes", fixes=[dict(issue=r, needs_decision="none")])
                                     for r in reasons[:count]]
                            code = self.run_lead(FIRST, resolved=TWO, finals=fixes)
                        else:
                            checks = dict(zip("cd"[:count], source.split("/")))
                            bad = [h for h, kind in checks.items() if kind in ("assert", "suite")]
                            code = self.run_with_failed_suite(CHAIN, bad, checks)
                        io = self.io
                        self.assertEqual(names(self.drive).count(BUILDER), 2 + limit, io.issue_comments(7)[-1][:250])
                    self.assertEqual(code, expected)
                    self.assertEqual("needs-coordinator" in io.held, bool(expected))

    def test_review_and_program_checks_have_separate_limits(self):
        reviews = (FIRST, failed_check(PLAIN, needs_decision="none"))
        code = self.run_with_failed_suite(CHAIN, "", {"d": "related"}, reviews)
        self.assertEqual(names(self.drive).count(BUILDER), 4, self.io.issue_comments(7)[-1][:250])
        tasks = [task.split("【本機附錄")[0] for task in self.drive.tasks[BUILDER]]
        self.assertIn(PLAIN, tasks[2])
        self.assertIn("test_d", tasks[3])
        self.assertEqual(code, 0)
        self.assertNotIn("needs-coordinator", self.io.held)

    def test_suite_failure_found_before_dispatch_continues_once(self):
        reason = "full-suite 失敗 (exit 1)"
        for resolved in (CHAIN, TWO):
            for bad_heads, expected in (("c", 0), ("cd", 2)):
                with self.subTest(two_stage=resolved is TWO, bad_heads=bad_heads):
                    code = self.run_with_failed_suite(resolved, bad_heads)
                    self.assertEqual(self.fixes(reason), 1, self.io.issue_comments(7)[-1])
                    self.assertEqual(code, expected)
                    self.assertEqual(self.io.held, {"needs-coordinator"} if expected else set())

    def test_first_wrong_requires_explicit_none(self):
        for value in ("permission", None):
            with self.subTest(value=value):
                wrong = dict(GOOD_BUILD, status="tests_wrong", pr="", blockers=[PLAIN])
                if value:
                    wrong["needs_decision"] = value
                code = self.run_lead(builds=[wrong, GOOD_BUILD])
                order = names(self.drive)
                self.assertEqual(order[order.index(BUILDER):], [BUILDER])
                self.assert_escalated(code, value or "needs_decision")
                self.assertIn("needs-coordinator", self.io.held)

    def test_second_wrong_test_report_needing_decision_escalates(self):
        reason = "測試前提未使用實際加法，保留原斷言"
        for fields, listed in (({}, "needs_decision"), ({"needs_decision": "scope"}, "scope")):
            with self.subTest(listed=listed):
                wrong = dict(GOOD_BUILD, status="tests_wrong", pr="")
                first = dict(wrong, blockers=["測試前提缺少暫存目錄"], needs_decision="none")
                second = dict(wrong, blockers=[reason], **fields)
                code = self.run_lead(builds=[first, second, GOOD_BUILD])
                self.assertEqual(names(self.drive)[-1], BUILDER)
                self.assert_escalated(code, listed, reason)

    def test_unable_to_finish_report_lists_its_decision(self):
        blocked = dict(status="blocked_real", blockers=[PLAIN], needs_decision="permission")
        for role, script in (("builder", {"builds": [{**GOOD_BUILD, "pr": "", **blocked}]}),
                             ("test_writer", {"writers": [{**WROTE, "red_commits": [], **blocked}]})):
            with self.subTest(role=role):
                self.assert_escalated(self.run_lead(**script), "permission")

    def dispatched(self):
        self.assertEqual(self.run_lead(resolved=TWO), 0)
        for key in ("review-spec", "review-standards", "review-final", "test-writer", "builder"):
            yield key, next(n for n in names(self.drive) if key in n)

    def assert_decision_required(self, schema, fields):
        for node in [schema["properties"][field]["items"] for field in fields] or [schema]:
            self.assertIn("needs_decision", node["required"])
            self.assertEqual(set(node["properties"]["needs_decision"]["enum"]), VALUES)

    def test_result_format_limits_decision_values(self):
        for key, name in self.dispatched():
            with self.subTest(role=key):
                fields = {"review-spec": ("findings", "checks"), "review-standards": ("findings", "checks"),
                          "review-final": ("fixes",)}.get(key, ())
                self.assert_decision_required(self.schemas[name], fields)

    def test_task_explains_each_decision_value(self):
        for key, name in self.dispatched():
            with self.subTest(role=key):
                task = self.drive.tasks[name][0]
                self.assertIn("needs_decision", task)
                for value, meaning in {**MEANINGS, "seam": "新增"}.items():
                    self.assertRegex(task, rf"(?a:\b{value}\b)[^\n]{{0,30}}{meaning}")
                self.assertRegex(task, r"(?a:\bnone\b)")
                self.assertIn("修改範圍判斷", task)
                self.assertIn("排序規則", task)

    def test_acceptance_role_receives_decision_contract(self):
        self.assertEqual(self.run_lead(), 0)
        name = next(n for n in names(self.drive) if "tester" in n)
        task = self.drive.tasks[name][0]
        for value in ("needs_decision", *VALUES):
            self.assertRegex(task, rf"(?a:\b{value}\b)")
        self.assert_decision_required(self.schemas[name], ("findings", "checks"))


if __name__ == "__main__":
    unittest.main()
