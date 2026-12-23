import json
import unittest

import _paths  # noqa: F401
import lead
import lead_run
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


def returned(*fixes):
    return dict(verdict="fixes", summary="需修正", fixes=list(fixes))


class BaseReturnRoundsTest(unittest.TestCase):
    def run_lead(self, finals, patches=("same",) * 3, spec=None, limit=3, interrupted=False):
        s = two_stage(final=finals)
        if spec:
            s.drive.on("review-spec", *map(ok, spec))
        if interrupted:
            s.drive.on("builder", ok(GOOD_BUILD), RUNNING, ok(GOOD_BUILD))
        step, builds, finals_started, rows = 0, 0, 0, {}

        def dispatch(argv):
            nonlocal step, builds
            result = s.drive(argv)
            if argv[argv.index("--name") + 1] == "i7-codex-builder" and result[0] == 0:
                builds += 1
                step = min(builds, len(HEADS)) - 1
                s.io.snap = dict(s.io.snap, head_sha=HEADS[step])
            return result

        def new_runner():
            return make(s.tmp, drive=dispatch, io=s.io, herdr_run=s.fh, resolved=TWO,
                        patch_id_fn=lambda: patches[step])[0]

        runner = new_runner()
        s.io.pr_binding = lambda pr: dict(repo="o/r", pr=pr, base="agent", head_sha=HEADS[step], head_ref=runner.branch)
        s.io.snap = dict(s.io.snap, head_sha=HEADS[step])

        def start(name):
            nonlocal finals_started
            if name.startswith(FINAL):
                failed = FAILURE in finals[min(finals_started, len(finals) - 1)]["fixes"]
                finals_started += 1
                rows[HEADS[step]] = dict(context="full-suite", creator={"login": "fin-acct"},
                                         state="failure" if failed else "success",
                                         description=f"test --all (exit {int(failed)}) tests=1")

        def statuses(*args):
            for sha, row in rows.items():
                if any(f"commits/{sha}/statuses" in arg for arg in args):
                    return json.dumps([[row]])
            return "[]"

        s.drive.after_start = start
        s.io.gh = statuses

        def run():
            io = LeadIO([])
            io.verify, io.fix, io.fix_rounds = runner.verify, runner.fix, runner.fix_rounds
            io.merge = lambda issue, binding: LeadIO.merge(io, issue)
            lead.run_issue(7, io, max_failures=limit)
            return io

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
                reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS), limit=1)
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_base_mention_with_independent_defect_requires_full_review_and_counts_once(self):
        for reason in ("分支落後，請合併主線並修復本 PR 遺漏的權限檢查",
                       "分支落後，請合併主線。本 PR 的權限檢查條件寫反，請修正。",
                       "分支落後 origin/agent 2 個提交並漏掉 parse() 的空字串檢查",
                       "herdr-tracks/use/lead.py:250 的條件寫反，與分支落後無關，請修正"):
            with self.subTest(reason=reason):
                reviews, count, _ = self.run_lead((returned(reason), FINAL_PASS))
                expected = sorted(f"{name}-r2" for name in FIRST_STAGE)
                self.assertEqual((sorted(reviews[4:7]), reviews[7:], count), (expected, [f"{FINAL}-r2"], 1))

    def test_reported_base_reason_with_added_defect_requires_full_review_and_counts_once(self):
        defect = "本 PR 的權限檢查條件寫反，請修正。"
        for label, reason in (("缺少 base", "缺少 base 的修正，而且 herdr-tracks/use/lead.py:250 漏掉逾時處理"),
                              ("主線既有缺陷", "測試失敗是主線既有缺陷 #834，請合併 origin/agent。" + defect),
                              ("#825", ISSUE_825 + defect), ("#774", ISSUE_774 + defect)):
            with self.subTest(reason=label):
                reviews, count, _ = self.run_lead((returned(reason), FINAL_PASS))
                expected = sorted(f"{name}-r2" for name in FIRST_STAGE)
                self.assertEqual((sorted(reviews[4:7]), reviews[7:], count), (expected, [f"{FINAL}-r2"], 1))

    def test_base_only_return_naming_function_repeats_only_final_without_counting(self):
        reason = "分支落後，缺少 base 對 foo() 的修正，請合併 origin/agent，無需修改本 PR"
        reviews, count, _ = self.run_lead((returned(reason), FINAL_PASS))
        self.assertEqual((reviews[4:], count), ([f"{FINAL}-r2"], 0))

    def test_ci_or_unclear_return_repeats_first_stage_before_final(self):
        for reason in ("CI 檢查失敗，原因待查", "驗收未通過，原因不明"):
            with self.subTest(reason=reason):
                reviews, _, merged = self.run_lead((returned(reason), FINAL_PASS))
                self.assertEqual(sorted(reviews[4:7]), sorted(f"{name}-r2" for name in FIRST_STAGE))
                self.assertEqual((reviews[7:], merged), ([f"{FINAL}-r2"], True))

    def test_sync_instructions_repeat_only_final_without_counting(self):
        for reason in ("分支落後，請先合併主線", "分支落後 origin/agent 9 筆",
                       "缺少 #834 的修正，請先合併 origin/agent", "請先合併 origin/agent"):
            with self.subTest(reason=reason):
                reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS))
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_branch_behind_by_commits_repeats_only_final_without_counting(self):
        reason = "分支落後 origin/agent 2 個提交"
        reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS))
        self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_location_without_diagnosis_requires_fresh_review(self):
        reason = "herdr-tracks/use/lead.py:250 原因尚未釐清"
        reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS))
        self.assertEqual(sorted(reviews[4:7]), sorted(f"{name}-r2" for name in FIRST_STAGE))
        self.assertEqual((reviews[7:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_return_citing_fix_from_another_issue_requires_fresh_review(self):
        for reason in ("summary_names() 漏掉#834的修正", "summary_names() 漏掉 #834 的修正"):
            with self.subTest(reason=reason):
                reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS))
                self.assertEqual(sorted(reviews[4:7]), sorted(f"{name}-r2" for name in FIRST_STAGE))
                self.assertEqual((reviews[7:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_merge_base_for_function_fix_repeats_only_final_regardless_of_spacing(self):
        for reason in ("請合併 base 以取得 foo() 的修正", "請合併base以取得 foo() 的修正"):
            with self.subTest(reason=reason):
                reviews, count, merged = self.run_lead((returned(reason), FINAL_PASS))
                self.assertEqual((reviews[4:], count, merged), ([f"{FINAL}-r2"], 0, True))

    def test_sync_instruction_with_independent_defect_requires_full_review_and_counts_once(self):
        for sync in ("請先合併 origin/agent", "請合併base以取得 foo() 的修正", "缺少 #834 的修正，請先合併 origin/agent"):
            with self.subTest(sync=sync):
                reviews, count, merged = self.run_lead((returned(sync + "，並補上 parse() 的空字串檢查"), FINAL_PASS))
                self.assertEqual(sorted(reviews[4:7]), sorted(f"{name}-r2" for name in FIRST_STAGE))
                self.assertEqual((reviews[7:], count, merged), ([f"{FINAL}-r2"], 1, True))

    def test_first_stage_return_for_missing_base_fix_repeats_first_stage(self):
        checks = [dict(finding("spec")["checks"][0], **{"pass": False, "reason": ISSUE_825}),
                  *finding("spec")["checks"][1:]]
        reviews, _, merged = self.run_lead((FINAL_PASS,), spec=(finding("spec", checks=checks), finding("spec")))
        self.assertEqual(sorted(reviews[:3]), sorted(FIRST_STAGE))
        self.assertEqual(sorted(reviews[3:6]), sorted(f"{name}-r2" for name in FIRST_STAGE))
        self.assertEqual((reviews[6:], merged), ([f"{FINAL}-r2"], True))

    def test_base_return_resumed_after_interruption_does_not_use_up_the_limit(self):
        reviews, count, merged = self.run_lead((returned(ISSUE_825), returned(BUG), FINAL_PASS),
                                               patches=("same", "same", "fixed"), limit=1, interrupted=True)
        self.assertEqual((reviews[4:5], reviews[-1], count, merged), ([f"{FINAL}-r2"], f"{FINAL}-r3", 1, True))

    def test_limit_counts_code_returns_but_not_base_returns(self):
        with self.subTest("base 退回後的程式問題仍可修正一次"):
            reviews, count, merged = self.run_lead((returned(ISSUE_825), returned(BUG), FINAL_PASS),
                                                   patches=("same", "same", "fixed"), limit=1)
            self.assertEqual((reviews[4:5], reviews[-1], count, merged), ([f"{FINAL}-r2"], f"{FINAL}-r3", 1, True))
        with self.subTest("修改內容改變的完整測試失敗仍計次"):
            reviews, count, merged = self.run_lead((returned(FAILURE),), patches=("first", "second", "third"), limit=1)
            self.assertEqual((reviews[-1], count, merged), (f"{FINAL}-r2", 1, False))
