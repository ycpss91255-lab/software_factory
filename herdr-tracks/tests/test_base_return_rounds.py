import json
import unittest

import _paths  # noqa: F401
import herdr_drive
import lead
import lead_run
import round_restart
from test_base_return import install_suite, suite_row
from test_lead_run import GOOD_BUILD, finding, make, ok
from test_reuse_suite import BUG, FAILURE
from test_stale_verdict import HEAD_A, HEAD_B, RUNNING
from test_two_stage_review import FINAL_PASS, LeadIO, TWO, called, two_stage


HEADS = (HEAD_A, HEAD_B, "c" * 40)
FIRST_STAGE = ("i7-codex-review-spec", "i7-codex-review-standards", "i7-claude-tester")
FINAL = "i7-claude-review-final"
ISSUE_825 = ("herdr-tracks/use/lead_decision.py:311：分支落後 origin/agent，仍呼叫 accept.py 沒有提供的 accept.summary_names，"
             "test_lead_decision* 3 項與 test_lead_whitelist* 6 項因此失敗。請 builder 以固定入口 merge_base.py 合併 "
             "origin/agent（2391ad7，含 #834 的修正）並推送，不要在本 PR 另改該檔或測試。")
ISSUE_774 = ("herdr-tracks/use/lead_decision.py:311 呼叫 accept 已不提供的 summary_names，造成 test_lead_whitelist_* 與 "
             "test_lead_decision_* 共 9 項失敗。這是主線既有缺陷 #834，不是本 PR 造成，修正 PR #837 已合併到 agent。"
             "請 builder 以 merge_base.py 合併 origin/agent 並推送，不需修改本 PR 的程式或測試，再對新 head 重跑完整測試。")


FINAL_PASS = dict(FINAL_PASS, return_reasons=[])


def returned(*fixes, reasons=("defect",)):
    return dict(verdict="fixes", summary="需修正", fixes=list(fixes), return_reasons=list(reasons))


class BaseReturnRoundsTest(unittest.TestCase):
    def run_lead(self, finals, patches=("same",) * 3, spec=None, limit=3, interrupted=False,
                 behind=(2, 0, 0), rewrite=None, suite_exits=None, final_status=None, remote=None, advance_after_pass=False,
                 ci=False):
        local = list(behind)
        resolved = dict(TWO, full_suite_ci_check="full-suite") if ci else TWO
        s = two_stage(final=finals)
        if spec:
            s.drive.on("review-spec", *map(ok, spec))
        if interrupted:
            s.drive.on("builder", ok(GOOD_BUILD), RUNNING, ok(GOOD_BUILD))
        step, builds, rows = 0, 0, {}
        exits = dict(zip(HEADS, suite_exits or ()))

        def ci_row(code):
            return dict(suite_row(code), creator={"login": "github-actions[bot]"})

        if ci:
            rows.update((head, ci_row(exits.get(head, 0))) for head in HEADS)

        def dispatch(argv):
            nonlocal step, builds
            result = s.drive(argv)
            name = argv[argv.index("--name") + 1]
            if rewrite and name == f"{FINAL}-r2":
                with open(argv[argv.index("--schema-file") + 1], encoding="utf-8") as stream:
                    if herdr_drive.validate(json.loads(result[1])["result"], json.load(stream)):
                        return 0, json.dumps(ok(rewrite)[1])
            if name == "i7-codex-builder" and result[0] == 0:
                builds += 1
                step = min(builds, len(HEADS)) - 1
                s.io.snap = dict(s.io.snap, head_sha=HEADS[step])
            return result

        def new_runner():
            instance = make(s.tmp, drive=dispatch, io=s.io, herdr_run=s.fh, resolved=resolved,
                        patch_id_fn=lambda: patches[step])[0]

            shell = instance.sh

            def git(argv, timeout=None):
                if "fetch" in argv and "origin" in argv and HEADS[step] in rows and remote is not None:
                    if remote[step] is None:
                        return 128, "fatal: unable to access origin"
                    local[step] = remote[step]
                    return 0, ""
                if "rev-list" in argv and "--count" in argv:
                    if any(arg.startswith(("agent..", "origin/agent..")) for arg in argv):
                        return 0, "3"
                    if local[step] is None:
                        return 128, "fatal: bad revision"
                    return 0, str(local[step])
                return shell(argv, timeout)

            instance.sh = git
            install_suite(instance, s.io, exits, rows)
            return instance

        runner = new_runner()
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=HEADS[step], head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=HEADS[step])

        def start(name):
            if name.startswith(FINAL) and step == 0 and final_status is not None:
                rows[HEAD_A] = (ci_row if ci else suite_row)(1) if final_status == "failure" else {}

        s.drive.after_start = start

        def run():
            io = LeadIO([])
            io.verify, io.fix, io.fix_rounds = runner.verify, runner.fix, runner.fix_rounds
            io.merge = lambda issue, binding: LeadIO.merge(io, issue)
            lead.run_issue(7, io, max_failures=limit)
            return io

        if advance_after_pass:
            self.assertEqual(runner.verify(7)["review"], "pass")
            step, builds = 1, 2
            s.io.snap = dict(s.io.snap, head_sha=HEADS[step])
        if interrupted:
            with self.assertRaises(lead_run.Waiting):
                run()
            runner = new_runner()
            runner.ctx.update(pr=12, built=True)
        io = run()
        reviews = [n for n in called(s) if n.startswith(FIRST_STAGE + (FINAL,))]
        return reviews, runner.fix_rounds(), "merge" in io.log

    def test_reported_missing_base_fix_repeats_only_final_and_merges(self):
        for reason in (ISSUE_825, ISSUE_774):
            with self.subTest(reason=reason[:50]):
                reviews, count, merged = self.run_lead((returned(reason, reasons=["behind_base"]), FINAL_PASS), limit=1)
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_defect_repeats_first_stage_regardless_of_wording(self):
        for reason in ("CI 檢查失敗，原因待查", "驗收未通過，原因不明", "summary_names() 漏掉#834的修正",
                       "parse() 漏掉主線的修正", "summary_names() 漏掉主線的修正",
                       "summary_names() 未處理 origin/agent的變更", "請先合併 origin/agent", BUG):
            with self.subTest(reason=reason):
                self.assert_full_retry(returned(reason))

    def test_verified_behind_base_repeats_only_final_regardless_of_wording(self):
        for reason in ("CI 檢查失敗，原因待查", "summary_names() 漏掉#834的修正", "parse() 漏掉主線的修正",
                       "summary_names() 漏掉主線的修正", "summary_names() 未處理 origin/agent的變更", BUG):
            with self.subTest(reason=reason):
                reviews, count, merged = self.run_lead((returned(reason, reasons=["behind_base"]), FINAL_PASS), limit=1)
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def assert_full_retry(self, first, **kwargs):
        reviews, count, merged = self.run_lead((first, FINAL_PASS), **kwargs)
        self.assertEqual(sorted(reviews[4:7]), sorted(f"{name}-r2" for name in FIRST_STAGE))
        self.assertEqual((reviews[7:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_minor_finding_requires_first_stage_on_new_head(self):
        minor = dict(file="a.py", issue="名稱不清楚", fix="改名", severity="minor")
        s = two_stage(final=(FINAL_PASS,))
        s.drive.on("review-spec", ok(finding("spec", [minor])), ok(finding("spec")))
        runner = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO, patch_id_fn=lambda: "same")[0]
        install_suite(runner, s.io, {HEAD_A: 1}, {})
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=s.io.snap["head_sha"],
                                         head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=HEAD_A)
        self.assertEqual(runner.verify(7)["review"], "return")
        before = len(called(s))
        s.io.snap = dict(s.io.snap, head_sha=HEAD_B)
        self.assertEqual(runner.verify(7)["review"], "pass")
        reviews = [n for n in called(s)[before:] if n.startswith(FIRST_STAGE + (FINAL,))]
        self.assertEqual(sorted(reviews[:3]), sorted(f"{name}-r2" for name in FIRST_STAGE))
        self.assertEqual(reviews[3:], [f"{FINAL}-r2"])

    def test_minor_survives_final_only_retry_before_suite_return(self):
        minor = dict(file="a.py", issue="名稱不清楚", fix="改名", severity="minor")
        reviews, count, merged = self.run_lead(
            (FINAL_PASS, FINAL_PASS), suite_exits=(0, 1, 0),
            spec=(finding("spec", [minor]), finding("spec")), advance_after_pass=True, behind=(0, 0, 0))
        self.assertEqual(sorted(reviews[:3]), sorted(FIRST_STAGE))
        self.assertEqual(reviews[3:4], [FINAL])
        self.assertEqual((sorted(reviews[4:-1]), reviews[-1], count, merged),
                         (sorted(f"{name}-r3" for name in FIRST_STAGE), f"{FINAL}-r3", 1, True))

    def test_minor_finding_counts_full_suite_return_as_failure(self):
        minor = dict(file="a.py", issue="名稱不清楚", fix="改名", severity="minor")
        _, count, merged = self.run_lead((FINAL_PASS,), suite_exits=(1, 0),
                                         spec=(finding("spec", [minor]), finding("spec")))
        self.assertEqual((count, merged), (1, True))

    def test_first_stage_return_for_missing_base_fix_repeats_first_stage(self):
        checks = [dict(finding("spec")["checks"][0], **{"pass": False, "reason": ISSUE_825}),
                  *finding("spec")["checks"][1:]]
        reviews, _, merged = self.run_lead((FINAL_PASS,), spec=(finding("spec", checks=checks), finding("spec")))
        self.assertEqual(sorted(reviews[:3]), sorted(FIRST_STAGE))
        self.assertEqual(sorted(reviews[3:6]), sorted(f"{name}-r2" for name in FIRST_STAGE))
        self.assertEqual((reviews[6:], merged), ([f"{FINAL}-r2"], True))

    def test_base_return_resumed_after_interruption_does_not_use_up_the_limit(self):
        reviews, count, merged = self.run_lead((returned(ISSUE_825, reasons=["behind_base"]), returned(BUG), FINAL_PASS),
                                               patches=("same", "same", "fixed"), limit=1, interrupted=True)
        self.assertEqual((reviews[4:5], reviews[-1], count, merged), ([f"{FINAL}-r2"], f"{FINAL}-r3", 1, True))

    def test_limit_counts_code_returns_but_not_base_returns(self):
        with self.subTest("base 退回後的程式問題仍可修正一次"):
            reviews, count, merged = self.run_lead((returned(ISSUE_825, reasons=["behind_base"]), returned(BUG), FINAL_PASS),
                                                   patches=("same", "same", "fixed"), limit=1)
            self.assertEqual((reviews[4:5], reviews[-1], count, merged), ([f"{FINAL}-r2"], f"{FINAL}-r3", 1, True))
        with self.subTest("修改內容改變的完整測試失敗仍計次"):
            reviews, count, merged = self.run_lead((FINAL_PASS,), patches=("first", "second", "third"),
                                                   suite_exits=(1, 1, 1), limit=1)
            self.assertEqual((sorted(reviews[3:]), count, merged),
                             (sorted(f"{name}-r2" for name in FIRST_STAGE), 1, False))

    def test_invalid_final_reasons_require_rewrite_before_next_fix(self):
        missing = returned("原因不明")
        del missing["return_reasons"]
        for invalid in (missing, returned("原因不明", reasons=[]), returned("原因不明", reasons=["ci"]),
                        returned("原因不明", reasons=["defect", "ci"]), dict(returned("原因不明"), return_reasons="defect")):
            with self.subTest(invalid=invalid):
                reviews, count, merged = self.run_lead(
                    (returned(ISSUE_825, reasons=["behind_base"]), invalid, FINAL_PASS), rewrite=FINAL_PASS)
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_remote_advances_during_final_with_stale_local_base(self):
        first = returned(ISSUE_825, reasons=["behind_base"])
        reviews, count, merged = self.run_lead((first, FINAL_PASS), behind=(0, 0), remote=(1, 0))
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_fetch_failure_cannot_confirm_cached_behind_count(self):
        self.assert_full_retry(returned(ISSUE_825, reasons=["behind_base"]), remote=(None, 0))

    def test_three_fixes_with_two_reasons_require_rewrite(self):
        first = returned(ISSUE_825, reasons=["behind_base"])
        invalid = returned(ISSUE_774, "缺少測試", BUG, reasons=["behind_base", "defect"])
        reviews, count, merged = self.run_lead((first, invalid, FINAL_PASS), behind=(2, 1, 0), rewrite=FINAL_PASS)
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_one_fix_with_two_reasons_requires_rewrite(self):
        first = returned(ISSUE_825, reasons=["behind_base"])
        invalid = returned(ISSUE_774, reasons=["behind_base", "defect"])
        reviews, count, merged = self.run_lead((first, invalid, FINAL_PASS), behind=(2, 1, 0), rewrite=FINAL_PASS)
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_still_mismatched_after_rewrite_retains_each_repeated_defect(self):
        fixes = [ISSUE_774, "缺少測試", BUG]
        invalid = returned(*fixes, reasons=["behind_base", "defect"])
        for item in fixes:
            with self.subTest(item=item):
                reviews, count, merged = self.run_lead(
                    (returned(item), invalid, FINAL_PASS), behind=(0, 1, 0), rewrite=invalid)
                self.assertEqual((reviews[-1], count, merged), (f"{FINAL}-r2", 1, False))
        reviews, count, merged = self.run_lead(
            (returned("不同缺陷"), invalid, FINAL_PASS), behind=(0, 1, 0), rewrite=invalid)
        self.assertEqual(sorted(reviews[8:11]), sorted(f"{name}-r3" for name in FIRST_STAGE))
        self.assertEqual((reviews[11:], count, merged), ([f"{FINAL}-r3"], 2, True))

    def test_still_mismatched_verified_reasons_count_as_defect(self):
        first = returned(ISSUE_825, reasons=["behind_base"])
        for fixes, reasons in (([ISSUE_774, BUG], ["behind_base"]), ([ISSUE_774], ["behind_base", "behind_base"])):
            with self.subTest(fixes=len(fixes), reasons=len(reasons)):
                invalid = returned(*fixes, reasons=reasons)
                reviews, count, merged = self.run_lead((first, invalid, FINAL_PASS), behind=(2, 1, 0), rewrite=invalid)
                self.assertEqual(reviews[4:5], [f"{FINAL}-r2"])
                self.assertEqual(sorted(reviews[5:8]), sorted(f"{name}-r3" for name in FIRST_STAGE))
                self.assertEqual((reviews[8:], count, merged), ([f"{FINAL}-r3"], 1, True))

    def test_unverified_behind_base_counts_as_defect(self):
        self.assert_full_retry(returned(ISSUE_825, reasons=["behind_base"]), behind=(0, 0, 0))

    def test_unverified_full_suite_counts_as_defect(self):
        for fixes, reasons in (([FAILURE], ["full_suite"]), ([ISSUE_825, FAILURE], ["behind_base", "full_suite"])):
            with self.subTest(reasons=reasons):
                self.assert_full_retry(returned(*fixes, reasons=reasons), suite_exits=(0, 0))

    def test_reason_that_cannot_be_checked_counts_as_defect(self):
        both = ["behind_base", "full_suite"]
        for name, fixes, reasons, behind, status in (
                ("無法計算落後筆數", [ISSUE_825], ["behind_base"], (None, 0), None),
                ("只有完整測試失敗屬實", [ISSUE_825, FAILURE], both, (0, 0), "failure"),
                ("沒有完整測試紀錄", [FAILURE], ["full_suite"], (2, 0), "missing")):
            with self.subTest(name):
                self.assert_full_retry(returned(*fixes, reasons=reasons), behind=behind, final_status=status)

    def test_recorded_return_without_reasons_repeats_first_stage(self):
        for reason, code in ((ISSUE_825, [ISSUE_825]), (FAILURE, [])):
            with self.subTest(reason=reason[:50]):
                s = two_stage(final=(FINAL_PASS,))
                feedback = f"最後把關退回（修正後從第一段審查重跑）：\n1. {reason}"
                old = dict(restarted=True, pr=12, head=HEAD_A, patch_id="same", review_items=[["final", reason]],
                           stages=dict(code_review="pass", final="fixes", full_suite="failure", code_fixes=code),
                           verdict=dict(review="return", feedback=feedback, suggestions=[], pre_existing=[]),
                           problems=[["最後把關", item] for item in code], fix=dict(feedback=feedback, done=True))
                round_restart.update_state(s.box, 7, fix_rounds=1, rounds={"1": old})
                runner = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO, patch_id_fn=lambda: "same")[0]
                s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=HEAD_B, head_ref=runner.branch)
                s.io.snap = dict(s.io.snap, head_sha=HEAD_B)
                install_suite(runner, s.io, {}, {})
                runner.ctx.update(pr=12, built=True, round=1)
                result = runner.verify(7)
                reviews = [n for n in called(s) if n.startswith(FIRST_STAGE + (FINAL,))]
                self.assertEqual(sorted(reviews[:3]), sorted(f"{name}-r2" for name in FIRST_STAGE), reviews)
                self.assertEqual((reviews[3:], runner.fix_rounds(), result["review"]), ([f"{FINAL}-r2"], 1, "pass"))

    def test_recorded_suite_return_without_first_stage_source_repeats_first_stage(self):
        s = two_stage(final=(FINAL_PASS,))
        feedback = f"最後把關退回（修正後從第一段審查重跑）：\n1. {FAILURE}"
        old = dict(restarted=True, pr=12, head=HEAD_A, patch_id="same", review_items=[["final", FAILURE]],
                   stages=dict(code_review="pass", final="fixes", full_suite="failure", return_reasons=["full_suite"]),
                   verdict=dict(review="return", feedback=feedback, suggestions=[], pre_existing=[]),
                   fix=dict(feedback=feedback, done=True))
        round_restart.update_state(s.box, 7, fix_rounds=1, rounds={"1": old})
        runner = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO, patch_id_fn=lambda: "same")[0]
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=HEAD_B, head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=HEAD_B)
        install_suite(runner, s.io, {}, {})
        runner.ctx.update(pr=12, built=True, round=1)
        result = runner.verify(7)
        reviews = [n for n in called(s) if n.startswith(FIRST_STAGE + (FINAL,))]
        self.assertEqual((sorted(reviews[:-1]), reviews[-1:], runner.fix_rounds(), result["review"]),
                         (sorted(f"{name}-r2" for name in FIRST_STAGE), [f"{FINAL}-r2"], 1, "pass"))

    def failed_suite_after_reused_pass(self, *findings):
        s = two_stage(final=(FINAL_PASS, FINAL_PASS))
        s.drive.on("review-spec", ok(finding("spec", findings)), ok(finding("spec")))
        runner = make(s.tmp, drive=s.drive, io=s.io, herdr_run=s.fh, resolved=TWO, patch_id_fn=lambda: "same")[0]
        install_suite(runner, s.io, {HEADS[2]: 1}, {HEAD_B: suite_row(0)})
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=s.io.snap["head_sha"],
                                         head_ref=runner.branch)
        rounds = []
        for head in (*HEADS, "d" * 40):
            before = len(called(s))
            s.io.snap = dict(s.io.snap, head_sha=head)
            review = runner.verify(7)["review"]
            rounds.append((sorted(n for n in called(s)[before:] if n.startswith(FIRST_STAGE + (FINAL,))), review))
        self.assertEqual(rounds[:3], [(sorted(FIRST_STAGE + (FINAL,)), "pass"), ([], "pass"),
                                      ([], "return")])
        return rounds[3]

    def test_minor_survives_reused_pass_before_suite_return(self):
        minor = dict(file="a.py", issue="名稱不清楚", fix="改名", severity="minor")
        self.assertEqual(self.failed_suite_after_reused_pass(minor),
                         (sorted(f"{name}-r4" for name in FIRST_STAGE + (FINAL,)), "pass"))

    def test_clean_first_stage_survives_reused_pass_before_suite_return(self):
        self.assertEqual(self.failed_suite_after_reused_pass(), ([f"{FINAL}-r4"], "pass"))

    def test_other_nonblocking_findings_count_suite_return_as_failure(self):
        major = dict(file="a.py", issue="缺少檢查", fix="補上", severity="major")
        proof = dict(command="python3 a.py", output="exit 1", sha="9" * 40, reproduces=True)
        for name, item in (("建議", major), ("既有問題", dict(major, base=proof))):
            with self.subTest(name):
                reviews, count, merged = self.run_lead((FINAL_PASS,), suite_exits=(1, 0),
                                                       spec=(finding("spec", [item]), finding("spec")))
                self.assertEqual(sorted(reviews[3:6]), sorted(f"{name}-r2" for name in FIRST_STAGE))
                self.assertEqual((reviews[6:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_failed_suite_reported_as_defect_repeats_first_stage(self):
        self.assert_full_retry(returned(FAILURE), final_status="failure")

    def test_two_early_suite_failures_preserve_clean_stage(self):
        reviews, count, merged = self.run_lead((FINAL_PASS,), suite_exits=(1, 1, 0), limit=1)
        self.assertEqual(sorted(reviews[:3]), sorted(FIRST_STAGE))
        self.assertEqual((reviews[3:], count, merged), ([f"{FINAL}-r3"], 0, True))

    def test_unverified_early_suite_failure_repeats_first_stage(self):
        crashed = dict(suite_row(1), state="error", description="test --all (exit 1) tests=0")
        for name, row in (("執行中斷", crashed), ("沒有提交狀態", {})):
            with self.subTest(name):
                reviews, count, merged = self.run_lead((FINAL_PASS,), suite_exits=((1, row), 0))
                self.assertEqual(sorted(reviews[:3]), sorted(FIRST_STAGE))
                self.assertEqual(sorted(reviews[3:6]), sorted(f"{name}-r2" for name in FIRST_STAGE))
                self.assertEqual((reviews[6:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_ci_suite_failure_during_final_repeats_only_final(self):
        first = returned(FAILURE, reasons=["full_suite"])
        reviews, count, merged = self.run_lead((first, FINAL_PASS), final_status="failure", behind=(0, 0), ci=True)
        self.assertEqual(reviews[3], FINAL)
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_suite_failure_during_final_verified_on_current_head(self):
        first = returned(FAILURE, reasons=["full_suite"])
        reviews, count, merged = self.run_lead((first, FINAL_PASS), final_status="failure", behind=(0, 0))
        self.assertEqual(reviews[3], FINAL)
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_consecutive_behind_base_reaches_third_final_without_failure(self):
        behind = returned(ISSUE_825, reasons=["behind_base"])
        reviews, count, merged = self.run_lead((behind, behind, FINAL_PASS), behind=(2, 1, 0), limit=1)
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2", f"{FINAL}-r3"], 0, True))
