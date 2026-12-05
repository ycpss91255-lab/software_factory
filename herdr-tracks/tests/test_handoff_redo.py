"""交接區塊不合格時退回寫出該留言的角色（#364），不是 builder。

- tester 的不合格留言：派給該輪 tester（依內文識別 tester-r3 找 agent），任務寫明錯誤並附骨架；builder 不被驅動；
- reviewer 的不合格留言：依內文識別（spec-r2）找到對應面向的 reviewer；
- 繞過：reviewer 留言沒有識別、無法判定是哪一位 → 回 blocker，絕不退給 builder；
- builder 自己的不合格留言、或還有其他閘門失敗 → 照舊退給 builder；
- 狀態檔記有該輪 agent 名稱時用記錄的名稱。
"""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
import _paths  # noqa: F401,E402  (shared、init、use 加入 sys.path，#287)
sys.path.insert(0, HERE)
import handoff  # noqa: E402
import round_restart  # noqa: E402
import test_gate_fail_count as g  # noqa: E402
import test_handoff_skeleton as sk  # noqa: E402
import test_lead_run as tlr  # noqa: E402


def names(drive):
    return [c[c.index("--name") + 1] for c in drive.calls]


def gh_user(drive, name):
    c = [c for c in drive.calls if c[c.index("--name") + 1] == name][-1]
    return c[c.index("--gh-user") + 1]


class RedoTest(unittest.TestCase):
    def run_once(self, s, state=None):
        runs = g.Runs()
        if state:
            round_restart.update_state(runs.box, 7, **state)
        r = runs.runner(s)
        res = r.verify(7)
        if res.get("gates_ok") is False:
            r.fix(7, res["feedback"])
        return r, res

    def test_tester_comment_goes_back_to_that_rounds_tester(self):
        r, res = self.run_once(g.snap(g.cmt(g.TESTER)))
        d = r.drive
        self.assertEqual(names(d), ["i7-claude-tester-r3"])
        self.assertEqual(gh_user(d, "i7-claude-tester-r3"), "tst")
        t = d.tasks["i7-claude-tester-r3"][-1]
        self.assertIn("缺少欄位 task_hash", t)
        self.assertIn("未知欄位 id", t)
        self.assertIn("tester-r3", t)
        b = sk.skeleton_block(t)
        self.assertEqual(handoff.validate(b), [])
        self.assertEqual((b["phase"], b["role"], b["head_sha"]), ("test", "tester", g.HEAD))

    def test_reviewer_comment_goes_back_by_identity_in_the_prose(self):
        bad = dict(g.TESTER, phase="review", role="reviewer")
        r, _ = self.run_once(g.snap(g.cmt(bad, author="rev", prose="## spec-r2 審查")))
        self.assertEqual(names(r.drive), ["i7-claude-review-spec-r2"])
        self.assertEqual(gh_user(r.drive, "i7-claude-review-spec-r2"), "rev")
        self.assertEqual(sk.skeleton_block(r.drive.tasks["i7-claude-review-spec-r2"][-1])["role"], "reviewer")

    def test_reviewer_comment_without_identity_is_a_blocker_not_the_builder(self):
        bad = dict(g.TESTER, phase="review", role="reviewer")
        r, res = self.run_once(g.snap(g.cmt(bad, author="rev", prose="審查結論")))
        self.assertIn("blocker", res)
        self.assertNotIn("i7-codex-builder", names(r.drive))

    def test_builder_comment_still_goes_to_the_builder(self):
        bad = dict(g.TESTER, phase="build", role="builder")
        r, _ = self.run_once(g.snap(g.cmt(bad, author="bld", prose="完成實作")))
        self.assertEqual(names(r.drive), ["i7-codex-builder"])

    def test_other_gate_failures_still_go_to_the_builder(self):
        s = g.snap(g.cmt(g.TESTER))
        s["body"] = "沒有 Closes"
        r, _ = self.run_once(s)
        self.assertEqual(names(r.drive), ["i7-codex-builder"])

    def test_recorded_agent_name_is_used(self):
        state = {"rounds": {"3": {"agents": {"tester": {"id": "tester-r3", "name": "i7-claude-tester-r3x"}}}}}
        r, _ = self.run_once(g.snap(g.cmt(g.TESTER)), state=state)
        self.assertEqual(names(r.drive), ["i7-claude-tester-r3x"])

    def test_redo_task_is_stable_so_a_rerun_resumes_the_same_task(self):
        runs, tasks = g.Runs(), []
        for _ in range(2):   # 兩次重跑：全新的 Runner、同一個狀態檔
            r = runs.runner(g.snap(g.cmt(g.TESTER)))
            r.fix(7, r.verify(7)["feedback"])
            tasks.append(r.drive.tasks["i7-claude-tester-r3"][-1])
        self.assertEqual(tasks[0], tasks[1])
        self.assertEqual(r.fix_rounds(), 1)


if __name__ == "__main__":
    unittest.main()
