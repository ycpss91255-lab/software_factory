"""builder 完成前須在本機測試並記錄紅綠證據；證據不齊 supervisor 判定未完成（#118）。"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_workflow import HARNESS, SCRIPT, base_args, steps  # noqa: E402

EVIDENCE_OK = {"local_tests": True, "behavior_change": True, "red": True, "green": True,
               "red_reason": "預期的 KeyError：尚未處理空輸入", "pairs": 1}


def run_real(canned, **kw):
    """實跑流程（非 dry-run），agent() 依序回傳 canned。"""
    a = base_args()
    a.pop("dryRun")
    a.update(kw)
    p = subprocess.run(["node", HARNESS, SCRIPT, json.dumps(a), json.dumps(canned)], capture_output=True, text=True)
    return p.returncode, json.loads(p.stdout)


def build(evidence, status="done"):
    r = {"status": status, "summary": "完成", "pr": "<org>/<repo>#1", "blockers": [], "approvals": []}
    if evidence is not None:
        r["evidence"] = evidence
    return r


SPEC_OK = {"axis": "spec", "findings": [], "checks": [
    {"id": i, "pass": True, "reason": "符合"} for i in ("requirements_met", "evidence_verified", "single_event")]}
STD_OK = {"axis": "standards", "findings": [], "checks": [
    {"id": i, "pass": True, "reason": "符合"}
    for i in ("seam_only", "no_internal_mock", "independent_expected", "red_reason_match", "slice_pairs")]}


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class BuilderEvidencePromptTest(unittest.TestCase):
    def setUp(self):
        _, out = 0, json.loads(subprocess.run(["node", HARNESS, SCRIPT, json.dumps(base_args())],
                                              capture_output=True, text=True).stdout)
        self.task = steps(out)["i7-claude-supervisor"]["task"]

    def test_requires_local_test_before_done(self):
        self.assertIn("本機", self.task)
        self.assertIn("沒在本機跑過", self.task)

    def test_evidence_lives_in_commit_messages_not_pr_description(self):
        for needle in ("commit 訊息", "Red: <紅 commit SHA>", "Green: <綠 commit SHA>", "## Commit 對照表", "不重貼"):
            self.assertIn(needle, self.task)
        self.assertNotIn("## Red evidence", self.task)
        self.assertNotIn("## Green evidence", self.task)

    def test_pr_description_not_edited_after_creation(self):
        self.assertIn("建立後不得編輯", self.task)
        self.assertIn("留言", self.task)

    def test_red_reason_required(self):
        self.assertIn("為何因預期的原因失敗", self.task)

    def test_forced_red_needs_diff(self):
        self.assertIn("diff", self.task)

    def test_masks_secrets_and_personal_info(self):
        self.assertIn("遮蔽", self.task)

    def test_one_slice_one_pair_no_batch_tests(self):
        self.assertIn("一個行為對應一組紅綠 commit", self.task)
        self.assertIn("不先寫完所有測試", self.task)

    def test_supervisor_sends_back_when_evidence_missing(self):
        self.assertIn("證據不齊就退回", self.task)


@unittest.skipUnless(subprocess.run(["node", "--version"], capture_output=True).returncode == 0, "需要 node")
class EvidenceGateTest(unittest.TestCase):
    def test_sup_schema_requires_evidence(self):
        rc, out = run_real([build(EVIDENCE_OK), SPEC_OK, STD_OK])
        sup = out["schemas"][0]
        self.assertIn("evidence", sup["required"])
        ev = sup["properties"]["evidence"]
        for k in ("local_tests", "behavior_change", "red", "green", "red_reason", "pairs"):
            self.assertIn(k, ev["properties"])
            self.assertIn(k, ev["required"])

    def test_complete_evidence_proceeds_to_review(self):
        rc, out = run_real([build(EVIDENCE_OK), SPEC_OK, STD_OK])
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["agentCalls"], 3)  # supervisor + spec reviewer + standards reviewer
        self.assertNotIn("incomplete", out["result"])

    def _incomplete(self, evidence, needle):
        rc, out = run_real([build(evidence)])
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["agentCalls"], 1)  # 沒有進入 Review
        self.assertIn(needle, out["result"]["incomplete"])

    def test_missing_evidence_object_is_incomplete(self):
        self._incomplete(None, "證據")

    def test_missing_local_tests_is_incomplete(self):
        self._incomplete(dict(EVIDENCE_OK, local_tests=False), "本機測試")

    def test_missing_red_is_incomplete(self):
        self._incomplete(dict(EVIDENCE_OK, red=False), "紅燈")

    def test_missing_green_is_incomplete(self):
        self._incomplete(dict(EVIDENCE_OK, green=False), "綠燈")

    def test_empty_red_reason_is_incomplete(self):
        self._incomplete(dict(EVIDENCE_OK, red_reason=""), "紅燈原因")

    def test_zero_pairs_is_incomplete(self):
        self._incomplete(dict(EVIDENCE_OK, pairs=0), "紅綠 commit 對")

    def test_docs_only_change_needs_only_local_test(self):
        ev = {"local_tests": True, "behavior_change": False, "red": False, "green": False, "red_reason": "", "pairs": 0}
        rc, out = run_real([build(ev), SPEC_OK, STD_OK])
        self.assertEqual(rc, 0, out)
        self.assertEqual(out["agentCalls"], 3)
        self.assertNotIn("incomplete", out["result"])

    def test_docs_only_change_still_needs_local_test(self):
        ev = {"local_tests": False, "behavior_change": False, "red": False, "green": False, "red_reason": "", "pairs": 0}
        self._incomplete(ev, "本機測試")


if __name__ == "__main__":
    unittest.main()
