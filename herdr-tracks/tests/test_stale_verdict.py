"""修正後沿用舊 verdict 空轉（#355）：builder 推新 commit 後必須開新一輪、重新啟動 reviewer 與 tester；
同一個 head 重跑不得沿用或累加失敗次數。重現 Pilot 7 的路徑：lead_run 因 builder 還在跑（Waiting）結束、重跑時是新的
Runner（ctx 的輪次歸零），herdr_drive 以「名稱 + 任務內容 hash」快取結果。假 herdr、假 herdr_drive（快取放記憶體，不依賴結果檔路徑）。"""
import hashlib
import json
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead  # noqa: E402
import lead_run  # noqa: E402
import round_restart as rr  # noqa: E402
from handoff import check_comment, parse  # noqa: E402
from test_lead_run import GOOD_BUILD, PASS_CHECKS, finding, make, ok  # noqa: E402
from test_round_restart_runner import Setup  # noqa: E402

HEAD_A, HEAD_B = "a" * 40, "b" * 40
SPEC_FAIL = finding("spec", checks=[dict(PASS_CHECKS["spec"][0], **{"pass": False, "reason": "舊程式碼壞了"})] + PASS_CHECKS["spec"][1:])
SPEC_FAIL2 = finding("spec", checks=[dict(PASS_CHECKS["spec"][0], **{"pass": False, "reason": "新程式碼還有問題"})] + PASS_CHECKS["spec"][1:])
RUNNING = (5, {"status": "running", "agent_status": "working"})


class CachingDrive:
    """包住 LayoutDrive，模擬 herdr_drive 的快取：同一個 --name 且任務與 schema 的 hash 相同、先前已完成（結束碼 0），
    就直接回傳同一個結果，不消耗腳本、不交派。"""

    def __init__(self, inner):
        self.inner, self.cache, self.cached_hits = inner, {}, []

    def __getattr__(self, name):
        return getattr(self.inner, name)

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        with open(argv[argv.index("--task-file") + 1], encoding="utf-8") as f:
            task = f.read()
        with open(argv[argv.index("--schema-file") + 1], encoding="utf-8") as f:
            schema = json.load(f)
        key = (name, hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16])
        if key in self.cache:
            self.cached_hits.append(name)
            return self.cache[key]
        rc, out = self.inner(argv)
        if rc == 0:
            self.cache[key] = (rc, out)
        return rc, out


class Pilot:
    """同一個 box、同一組假 herdr 與快取；每次 process() 是一次新的 lead_run 行程（新的 Runner，ctx 歸零）。"""

    def __init__(self, pids=None):
        self.s = Setup()
        self.drive = CachingDrive(self.s.drive)
        self.head = HEAD_A
        self.pids = pids   # None：patch-id 跟著 head 走
        self.s.io.pr_binding = lambda pr: {"repo": "o/r", "pr": pr, "base": "agent", "head_sha": self.head,
                                           "head_ref": "feat/7-demo"}
        self.runner = None

    def pid(self):
        return self.pids() if self.pids else "p-" + self.head[:4]

    def new_runner(self):
        s = self.s
        self.runner, _, _ = make(s.tmp, drive=self.drive, io=s.io, herdr_run=s.fh, clock=lambda: 100.0, patch_id_fn=self.pid)
        return self.runner

    def process(self, max_failures=6):
        """一次 lead_run：續跑判定沒有找到 issue 上的 builder 交接（交接在 PR 上）＝從頭；builder 還在跑就以 Waiting 結束。"""
        r = self.new_runner()
        s = self.s

        class IO:
            log = []

            def verify(self, issue):
                return r.verify(issue)

            def fix(self, issue, feedback):
                self.log.append(("fix", feedback))
                r.fix(issue, feedback)

            def fix_rounds(self, issue):
                return r.fix_rounds(issue)

            def issue_url(self, issue):
                return "https://example.invalid/o/r/issues/7"

            def comment(self, issue, body):
                s.io.posted.append(body)
                return "https://example.invalid/c/1"

            def add_label(self, issue, label):
                self.log.append(("label", label))

            def notify(self, line):
                self.log.append(("notify", line))

        self.io = IO()
        try:
            return lead.run_issue(7, self.io, max_failures=max_failures)
        except lead_run.Waiting as w:
            return {"status": "waiting", "reason": w.reason}

    def fix_rounds(self):
        return rr.read_state(self.s.box, 7).get("fix_rounds", 0)

    def rounds(self):
        return rr.read_state(self.s.box, 7).get("rounds", {})

    def tasks(self, name):
        return self.s.drive.tasks.get(name, [])


def returned_once():
    """第 1 輪退回，builder 開始修正但還在跑：lead_run 以 Waiting 結束，fix_rounds＝1。"""
    p = Pilot()
    p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
    p.s.drive.on("review-spec", ok(SPEC_FAIL), ok(SPEC_FAIL2))
    first = p.process()
    assert first["status"] == "waiting", first
    assert p.fix_rounds() == 1
    return p


class NewCommitOpensANewRoundTest(unittest.TestCase):
    def test_after_the_builder_pushes_a_rerun_opens_round_two_and_counts_once(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)   # 修正完成並推送（head 變了），下一次修正又還在跑
        p.head = HEAD_B
        res = p.process()
        self.assertEqual(res["status"], "waiting")
        self.assertIn("2", p.rounds())
        self.assertEqual(p.rounds()["2"]["head"], HEAD_B)
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertIn("i7-claude-tester-r2", p.s.drive.started)
        self.assertEqual(p.fix_rounds(), 2)                 # 只加 1：第 1 輪的舊 verdict 沒有再被拿來退回
        self.assertNotIn("i7-claude-review-spec", p.drive.cached_hits)
        self.assertNotIn(("fix", p.rounds()["1"]["verdict"]["feedback"]), p.io.log)
        self.assertEqual(p.rounds()["1"]["head"], HEAD_A)

    def test_the_same_feedback_in_a_new_round_is_dispatched_to_the_builder_again(self):
        p = Pilot()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.s.drive.on("review-spec", ok(SPEC_FAIL))   # 第 2 輪的退回文字與第 1 輪逐字相同
        self.assertEqual(p.process()["status"], "waiting")
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        builds = len(p.tasks("i7-codex-builder"))
        res = p.process()
        self.assertEqual(res["status"], "waiting")     # 新一輪的修正要真的交派，不能拿第 1 輪修正的快取結果當完成
        self.assertEqual(p.fix_rounds(), 2)
        self.assertEqual(len(p.tasks("i7-codex-builder")) - builds, 2)   # 接續第 1 次修正 + 第 2 輪的新修正

    def test_the_builder_still_running_is_awaited_instead_of_rebuilt_or_rereviewed(self):
        p = returned_once()
        builds = len(p.tasks("i7-codex-builder"))
        for _ in range(3):   # 重跑多次、沒有新 commit：只等 builder，不重審、不累加
            self.assertEqual(p.process()["status"], "waiting")
        self.assertEqual(p.fix_rounds(), 1)
        self.assertEqual(list(p.rounds()), ["1"])
        later = p.tasks("i7-codex-builder")[builds:]
        self.assertTrue(later)
        self.assertTrue(all("本輪要處理的回饋" in t for t in later))   # 沒有把首次建置的任務重新交派給修正中的 builder

    def test_reruns_without_a_new_commit_neither_reuse_nor_count_and_terminate(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD))   # builder 回報修正完成，但沒有推新 commit（head 不變）
        res = p.process()
        self.assertEqual(res["status"], "blocked")
        self.assertEqual(p.fix_rounds(), 1)
        self.assertEqual(list(p.rounds()), ["1"])
        self.assertIn("head", p.s.io.posted[-1])
        res = p.process()                               # 再重跑一次：仍不累加
        self.assertEqual(p.fix_rounds(), 1)

    def test_legacy_round_without_a_head_is_stale(self):
        p = returned_once()
        st = rr.read_state(p.s.box, 7)
        for k in ("head", "fix"):
            st["rounds"]["1"].pop(k, None)   # 修正前寫下的狀態檔（Pilot 7 的 lead-157.state.json）沒有 head
        rr.update_state(p.s.box, 7, rounds=st["rounds"])
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertEqual(p.fix_rounds(), 2)

    def test_a_different_patch_id_with_the_same_head_is_a_new_round(self):
        seq = ["p1", "p1", "p2"]
        p = Pilot(pids=lambda: seq.pop(0) if len(seq) > 1 else seq[0])
        p.s.drive.on("builder", ok(GOOD_BUILD))
        p.s.drive.on("review-spec", ok(SPEC_FAIL), ok(finding("spec")))
        r = p.new_runner()
        self.assertEqual(r.verify(7)["review"], "return")
        self.assertEqual(r.verify(7)["review"], "return")   # 同 head 同 patch-id：不開新一輪
        self.assertNotIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertEqual(r.verify(7)["review"], "pass")     # 同 head、patch-id 不同：開新一輪重審
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)


class ReviewTaskBindsHeadTest(unittest.TestCase):
    def test_the_review_task_names_the_head_and_patch_id_so_a_stale_result_file_never_matches(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        for name in ("i7-claude-review-spec", "i7-claude-review-spec-r2", "i7-claude-tester-r2"):
            self.assertTrue(p.tasks(name), name)
        self.assertIn(HEAD_A, p.tasks("i7-claude-review-spec")[0])
        self.assertIn(HEAD_B, p.tasks("i7-claude-review-spec-r2")[0])
        self.assertIn("p-bbbb", p.tasks("i7-claude-tester-r2")[0])

    def test_round_handoff_comments_carry_the_head_sha(self):
        p = returned_once()
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.head = HEAD_B
        p.process()
        rounds = [c for c in p.s.io.posted if "review-round:" in c]
        self.assertEqual([parse(c)["head_sha"] for c in rounds], [HEAD_A, HEAD_B])
        for c in rounds:
            self.assertEqual(check_comment(c), [])



class RunIssueCountsWhatTheRunnerCountsTest(unittest.TestCase):
    """run_issue 的失敗計數跟著 io.fix_rounds 的實際增量走：Runner 沒有累加（同一輪結果再退回）就不算一次失敗。"""

    def make_io(self, results, counted):
        from test_lead import FakeIO as LeadFakeIO

        class IO(LeadFakeIO):
            n = 0

            def fix(self, issue, feedback):
                super().fix(issue, feedback)
                if counted:
                    IO.n += 1

            def fix_rounds(self, issue):
                return IO.n
        return IO(results)

    def test_a_return_the_runner_did_not_count_does_not_use_up_the_limit(self):
        bad = {"gates_ok": True, "review": "return", "feedback": "同一輪的結果"}
        io = self.make_io([bad, bad, bad, {"gates_ok": True, "review": "pass"}], counted=False)
        res = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(res["status"], "done")
        self.assertIn("merge", io.log)

    def test_counted_returns_still_hit_the_limit(self):
        bad = {"gates_ok": True, "review": "return", "feedback": "新一輪的結果"}
        io = self.make_io([bad, bad, bad, {"gates_ok": True, "review": "pass"}], counted=True)
        res = lead.run_issue(7, io, max_failures=2)
        self.assertEqual(res["status"], "blocked")
        self.assertNotIn("merge", io.log)



class ResumeFromStateTest(unittest.TestCase):
    """builder 的交接留在 PR 上、issue 上沒有：狀態檔已有同一個 PR 的審查輪次，就表示 builder 早已交付，
    續跑從驗收接（不把首次建置的任務重新交派給修正中的 builder）。"""

    def runner(self, rounds, number=12, state="OPEN"):
        p = Pilot()
        p.s.io.pr_state = lambda issue: {"number": number, "state": state, "headRefOid": HEAD_A}
        rr.update_state(p.s.box, 7, fix_rounds=1, rounds=rounds)
        return p.new_runner()

    def test_a_reviewed_open_pr_resumes_at_verify(self):
        r = self.runner({"1": {"restarted": True, "pr": 12, "head": HEAD_A, "verdict": {"review": "return"}}})
        self.assertEqual(r.resume_state(7), {"stage": "verify"})
        self.assertTrue(r.ctx["built"])
        self.assertEqual(r.ctx["pr"], 12)

    def test_rounds_of_another_pr_do_not_count(self):
        r = self.runner({"1": {"restarted": True, "pr": 5, "verdict": {"review": "return"}}})
        self.assertEqual(r.resume_state(7), {"stage": "start"})
        self.assertFalse(r.ctx["built"])


if __name__ == "__main__":
    unittest.main()
