"""閘門失敗計數（#364）：同一個 head 上同一則不合格的交接留言只計一次失敗，重跑不重複累加 fix_rounds。

- 同一則不合格留言重跑三次（三個全新的 Runner 共用同一個狀態檔）：fix_rounds 只加 1；
- 繞過：不同的不合格留言各自計數；換 head 後同一則留言再計一次；
- 同一行程內已處理過同一則不合格留言、閘門仍失敗：回傳 blocker（不無限迴圈）。
"""
import json
import os
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
sys.path.insert(0, os.path.join(HERE, "..", "gates"))
import pr_gates  # noqa: E402
import test_lead_run as tlr  # noqa: E402

HEAD = "66aac5bba55c4e74697f0b5d0176f73bbdead719"
TESTER = {"phase": "test", "role": "tester", "id": "tester-r3", "issue": 7, "pr": 12, "head_sha": HEAD,
          "status": "ok", "decisions": [], "blockers": [], "next": "lead 判定"}   # 多了 id、少了 task_hash


def cmt(block, author="tst", prose="## tester-r3 獨立驗證"):
    return {"body": f"{prose}\n\n```json\n{json.dumps(block, ensure_ascii=False)}\n```\n", "author": author}


def snap(*comments, head=HEAD):
    return dict(tlr.SNAP, comments=list(comments), commits=[{"sha": head, "subject": "docs(x): 說明（#7）", "files": []}])


class Runs:
    def __init__(self):
        self.tmp = tempfile.mkdtemp()
        self.box = os.path.join(self.tmp, "box")

    def runner(self, s):
        d = tlr.FakeDrive()
        d.on("builder", tlr.ok(tlr.GOOD_BUILD))
        d.on("tester", tlr.ok(tlr.finding("tester")))
        d.on("review-", tlr.ok(tlr.finding("spec")))
        r, d, _ = tlr.make(self.tmp, drive=d, io=tlr.FakeIO(snap=s), box=self.box)
        r.ctx.update(pr=12, built=True)
        return r

    def rerun(self, s):
        """一次重跑：全新的 Runner 驗收；閘門退回就交給 fix，再驗收一次（同一行程）。回傳最後的 verify 結果。"""
        r = self.runner(s)
        res = r.verify(7)
        if res.get("gates_ok") is False:
            r.fix(7, res["feedback"])
            res = r.verify(7)
        return r, res


class HandoffFailuresTest(unittest.TestCase):
    def test_failing_blocks_are_listed_with_author_role_and_errors(self):
        out = pr_gates.handoff_failures(snap(cmt(TESTER)), dict(pr_gates.DEFAULTS, trusted_authors=["tst"]))
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["author"], out[0]["role"]), ("tst", "tester"))
        self.assertIn("缺少欄位 task_hash", out[0]["errors"])
        self.assertIn("未知欄位 id", out[0]["errors"])
        self.assertIn("tester-r3", out[0]["body"])


class GateFailCountTest(unittest.TestCase):
    def test_same_bad_comment_rerun_three_times_counts_once(self):
        runs = Runs()
        for _ in range(3):
            r, _res = runs.rerun(snap(cmt(TESTER)))
        self.assertEqual(r.fix_rounds(), 1)

    def test_same_bad_comment_again_in_one_process_is_a_blocker_not_a_loop(self):
        runs = Runs()
        _, res = runs.rerun(snap(cmt(TESTER)))
        self.assertIn("blocker", res)
        self.assertIn("handoff_schema", res["blocker"])

    def test_missing_task_hash_alone_is_still_a_gate_failure(self):
        b = dict(TESTER, task_hash="h")
        b.pop("id")
        b.pop("task_hash")
        res = Runs().runner(snap(cmt(b))).verify(7)
        self.assertIs(res.get("gates_ok"), False)
        self.assertIn("缺少欄位 task_hash", res["feedback"])

    def test_different_bad_comments_are_counted_separately(self):
        runs = Runs()
        runs.rerun(snap(cmt(TESTER)))
        other = dict(TESTER, next="另一則")
        runs.rerun(snap(cmt(TESTER), cmt(other, author="rev", prose="spec-r3")))
        self.assertEqual(runs.runner(snap()).fix_rounds(), 2)

    def test_same_comment_on_a_new_head_counts_again(self):
        runs = Runs()
        runs.rerun(snap(cmt(TESTER)))
        runs.rerun(snap(cmt(TESTER), head="1" * 40))
        self.assertEqual(runs.runner(snap()).fix_rounds(), 2)


if __name__ == "__main__":
    unittest.main()
