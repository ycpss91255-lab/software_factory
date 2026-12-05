"""沿用 verdict 的條件（#358）：舊輪次缺 head 不沿用、既有輪次的審查對象不可改寫、新的決定要開新一輪審查。
狀態檔形狀重現 Pilot 7 的兩種卡住情況（路徑與編號已中性化）：
- 形狀 A：第 1 輪是修正前寫下的（沒有 head），patch-id 被改寫成最新 head 的值；第 2 輪沿用第 1 輪的退回。
- 形狀 B：head 不變（決定只要求改 PR 說明，不產生新 commit），只有新的決定。"""
import copy
import os
import sys
import unittest

HERE = os.path.dirname(__file__)
sys.path.insert(0, HERE)
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import round_restart as rr  # noqa: E402
from test_lead_run import GOOD_BUILD, SNAP, ok  # noqa: E402
from test_stale_verdict import HEAD_A, RUNNING, SPEC_FAIL, SPEC_FAIL2, Pilot  # noqa: E402

PR = 12
PID = "p-aaaa"   # Pilot 的 patch-id 跟著 head 走：HEAD_A → p-aaaa
FEEDBACK = "1. [major] x.py: 舊的退回 → 修"


def _agents(rnd):
    sfx = "" if rnd <= 1 else f"-r{rnd}"
    return {a: {"id": f"{a}-r{rnd}", "name": f"i7-claude-{core}{sfx}", "pane": f"w1:p{rnd}{a[0]}",
                "session": f'{{"kind": "id", "value": "s-{a}-{rnd}"}}'}
            for a, core in (("spec", "review-spec"), ("standards", "review-standards"), ("tester", "tester"))}


def _verdict():
    return {"review": "return", "feedback": FEEDBACK, "suggestions": [], "pre_existing": []}


def legacy_round_one():
    """修正前寫下的第 1 輪：沒有 head；patch-id 已被改寫成目前 head 的值。"""
    return {"started": 1.0, "restarted": True, "agents": _agents(1), "retired": [], "pr": PR, "patch_id": PID,
            "verdict": _verdict()}


def shape_a_pre():
    """形狀 A（沿用之前）：只有沒有 head 的第 1 輪。"""
    return {"rounds": {"1": legacy_round_one()}, "fix_rounds": 1}


def shape_reused():
    """形狀 A／B 的現場（沿用之後）：第 2 輪有 head，沿用第 1 輪（沒有 head）的退回，修正已回報完成。"""
    return {"rounds": {"1": legacy_round_one(),
                       "2": {"head": HEAD_A, "pr": PR, "patch_id": PID, "verdict": _verdict(), "reused_from": 1,
                             "fix": {"feedback": FEEDBACK, "done": True}}},
            "fix_rounds": 2}


def shape_b_headed(decision=None):
    """形狀 B（修正後的狀態檔）：第 1 輪有 head 與結果，修正已回報完成但沒有新 commit。"""
    rec = {"started": 1.0, "restarted": True, "agents": _agents(1), "retired": [], "pr": PR, "head": HEAD_A,
           "patch_id": PID, "verdict": _verdict(), "fix": {"feedback": FEEDBACK, "done": True}}
    if decision:
        rec["decision"] = decision
    return {"rounds": {"1": rec}, "fix_rounds": 1}


def decision_record(text, did):
    return {"author": "lead-acct", "body": f"owner 決定\n\n決定：{text}\n\n[decision:{did}]\n"}


class ReusableVerdictTest(unittest.TestCase):
    def test_a_previous_round_without_a_head_is_never_reused(self):
        self.assertIsNone(rr.reusable_verdict(shape_a_pre(), 2, PR, PID))

    def test_a_round_reused_from_a_headless_round_is_never_reused(self):
        self.assertIsNone(rr.reusable_verdict(shape_reused(), 3, PR, PID))

    def test_a_headed_round_with_the_same_patch_and_decision_is_reused(self):
        found = rr.reusable_verdict(shape_b_headed(), 2, PR, PID)
        self.assertEqual(found[0], 1)
        self.assertEqual(rr.reusable_verdict(shape_b_headed("d1"), 2, PR, PID, decision="d1")[0], 1)

    def test_a_different_decision_is_never_reused(self):
        self.assertIsNone(rr.reusable_verdict(shape_b_headed(), 2, PR, PID, decision="d1"))
        self.assertIsNone(rr.reusable_verdict(shape_b_headed("d1"), 2, PR, PID, decision="d2"))

    def test_same_target_requires_the_same_decision(self):
        rec = shape_b_headed("d1")["rounds"]["1"]
        self.assertTrue(rr.same_target(rec, PR, HEAD_A, PID, decision="d1"))
        self.assertFalse(rr.same_target(rec, PR, HEAD_A, PID, decision="d2"))
        self.assertFalse(rr.same_target(shape_b_headed()["rounds"]["1"], PR, HEAD_A, PID, decision="d1"))

    def test_verdict_source_must_have_a_head_along_the_reuse_chain(self):
        self.assertFalse(rr.verdict_trusted(shape_reused(), 2))
        self.assertFalse(rr.verdict_trusted(shape_a_pre(), 1))
        self.assertTrue(rr.verdict_trusted(shape_b_headed(), 1))

    def test_decision_key_hashes_the_decision_contents(self):
        a = [(0, "owner-1", "決定 A")]
        self.assertIsNone(rr.decision_key([]))
        self.assertEqual(rr.decision_key(a), rr.decision_key(list(a)))
        self.assertNotEqual(rr.decision_key(a), rr.decision_key([(0, "owner-1", "決定 B")]))
        self.assertNotEqual(rr.decision_key(a), rr.decision_key(a + [(3, "owner-2", "決定 C")]))


class RecordVerdictImmutableTest(unittest.TestCase):
    def setUp(self):
        import tempfile
        self.box = tempfile.mkdtemp()

    def test_an_existing_round_cannot_be_rewritten(self):
        rr.update_state(self.box, 7, **shape_a_pre())
        before = rr.read_state(self.box, 7)
        with self.assertRaises(rr.RoundImmutable):
            rr.record_verdict(self.box, 7, 1, PR, "p-bbbb", False, FEEDBACK, head="b" * 40)
        with self.assertRaises(rr.RoundImmutable):   # 補上 head 也算改寫既有結果
            rr.record_verdict(self.box, 7, 1, PR, PID, False, FEEDBACK, head=HEAD_A)
        self.assertEqual(rr.read_state(self.box, 7), before)

    def test_the_target_written_at_round_start_cannot_change(self):
        rr.update_state(self.box, 7, rounds={"3": {"restarted": True, "pr": PR, "head": HEAD_A, "patch_id": PID}})
        with self.assertRaises(rr.RoundImmutable):
            rr.record_verdict(self.box, 7, 3, PR, "p-bbbb", True, "", head=HEAD_A)
        rec = rr.record_verdict(self.box, 7, 3, PR, PID, True, "", head=HEAD_A)
        self.assertEqual(rec["verdict"]["review"], "pass")

    def test_recording_the_same_result_again_is_harmless(self):
        rr.update_state(self.box, 7, **shape_b_headed())
        rec = rr.record_verdict(self.box, 7, 1, PR, PID, False, FEEDBACK, head=HEAD_A)
        self.assertEqual(rec["verdict"], _verdict())


def seeded(state, records=(), pr_comments=()):
    p = Pilot()
    rr.update_state(p.s.box, 7, **copy.deepcopy(state))
    recs = list(records)
    p.s.io.issue_comment_records = lambda issue: list(recs)
    p.s.io.snap = dict(SNAP, comments=list(pr_comments))
    p.recs = recs
    return p


class Pilot157ShapeTest(unittest.TestCase):
    """形狀 A：重跑必須開新一輪，以全新 reviewer 與 tester 審查目前的 head。"""

    def test_before_reuse_a_headless_round_one_opens_round_two(self):
        p = seeded(shape_a_pre())
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.s.drive.on("review-spec", ok(SPEC_FAIL2))
        p.process()
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertNotIn("reused_from", p.rounds()["2"])
        self.assertEqual(p.rounds()["1"], legacy_round_one())

    def test_after_reuse_the_live_shape_opens_round_three(self):
        p = seeded(shape_reused())
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.s.drive.on("review-spec", ok(SPEC_FAIL2))
        p.process()
        self.assertIn("i7-claude-review-spec-r3", p.s.drive.started)
        self.assertEqual(p.rounds()["3"]["head"], HEAD_A)
        self.assertNotIn("reused_from", p.rounds()["3"])
        self.assertEqual(p.rounds()["1"], shape_reused()["rounds"]["1"])
        self.assertEqual(p.rounds()["2"], shape_reused()["rounds"]["2"])


class Pilot158ShapeTest(unittest.TestCase):
    """形狀 B：head 不變，只有新的決定；新決定必須開新一輪，同一個決定重跑不得重開。"""

    def test_live_shape_with_a_new_decision_opens_round_three(self):
        p = seeded(shape_reused(), [decision_record("只改 PR 對照表", "owner-1")])
        p.s.drive.on("builder", ok(GOOD_BUILD), RUNNING)
        p.s.drive.on("review-spec", ok(SPEC_FAIL2))
        p.process()
        self.assertIn("i7-claude-review-spec-r3", p.s.drive.started)

    def test_new_decision_reopens_same_decision_does_not_different_decision_does(self):
        p = seeded(shape_b_headed(), [decision_record("只改 PR 對照表，不改寫歷史", "owner-1")],
                   [{"author": "bld", "body": "對照表更正：3 組改標為回歸測試"}])
        p.s.drive.on("builder", ok(GOOD_BUILD))
        p.s.drive.on("review-spec", ok(SPEC_FAIL2), ok(SPEC_FAIL))
        self.assertEqual(p.new_runner().verify(7)["review"], "return")
        self.assertIn("i7-claude-review-spec-r2", p.s.drive.started)
        task = p.tasks("i7-claude-review-spec-r2")[0]
        self.assertIn("只改 PR 對照表，不改寫歷史", task)   # 審查任務附上決定內容
        self.assertIn("對照表更正：3 組改標為回歸測試", task)   # 與 PR 最新留言
        self.assertTrue(p.rounds()["2"].get("decision"))

        self.assertEqual(p.new_runner().verify(7)["review"], "return")   # 同一個決定重跑：沿用第 2 輪，不重開
        self.assertNotIn("i7-claude-review-spec-r3", p.s.drive.started)
        self.assertEqual(sorted(p.rounds()), ["1", "2"])

        p.recs.append(decision_record("改用另一種對照表格式", "owner-2"))
        p.new_runner().verify(7)                                          # 不同的決定：開新一輪
        self.assertIn("i7-claude-review-spec-r3", p.s.drive.started)


class OnlyOwnerDecisionsReopenTest(unittest.TestCase):
    """只有 --decision 記下的 owner 決定（[decision:owner-<hash>]）算新決定；lead 自己記錄的決定（合併前的 approve 等）不重開審查。"""

    def test_decision_key_ignores_lead_decisions(self):
        self.assertIsNone(rr.decision_key([(0, "i7-approve-abc123", "lead 決定：通過")]))
        owner = [(1, "owner-1", "只改 PR 對照表")]
        self.assertEqual(rr.decision_key([(0, "i7-approve-abc123", "lead 決定：通過")] + owner), rr.decision_key(owner))

    def test_a_lead_decision_does_not_reopen_the_round(self):
        p = seeded(shape_b_headed(), [decision_record("通過", "i7-approve-abc123")])
        p.s.drive.on("builder", ok(GOOD_BUILD))
        p.s.drive.on("review-spec", ok(SPEC_FAIL2))
        self.assertEqual(p.new_runner().verify(7)["review"], "return")
        self.assertNotIn("i7-claude-review-spec-r2", p.s.drive.started)
        self.assertEqual(sorted(p.rounds()), ["1"])


if __name__ == "__main__":
    unittest.main()
