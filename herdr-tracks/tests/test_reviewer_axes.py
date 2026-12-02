"""reviewer 拆成 Spec 與 Standards 兩面向，各用全新 context，結果分開回報；檢查測試品質（#119）。"""
import json
import os
import subprocess
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
from test_builder_evidence import EVIDENCE_OK, STD_OK, SPEC_OK, build, run_real  # noqa: E402
from test_workflow import HARNESS, SCRIPT, base_args, steps  # noqa: E402

NODE = subprocess.run(["node", "--version"], capture_output=True).returncode == 0


def plan_steps(**kw):
    a = base_args(**kw)
    out = json.loads(subprocess.run(["node", HARNESS, SCRIPT, json.dumps(a)], capture_output=True, text=True).stdout)
    return steps(out)


def with_check(base, cid, passed, reason="理由"):
    r = json.loads(json.dumps(base))
    for c in r["checks"]:
        if c["id"] == cid:
            c["pass"], c["reason"] = passed, reason
    return r


def without_check(base, cid):
    r = json.loads(json.dumps(base))
    r["checks"] = [c for c in r["checks"] if c["id"] != cid]
    return r


@unittest.skipUnless(NODE, "需要 node")
class ReviewerAxesPlanTest(unittest.TestCase):
    def test_standards_reviewer_always_present_and_separate(self):
        s = plan_steps()
        self.assertIn("i7-claude-review-standards", s)
        self.assertIn("i7-claude-review-logic", s)  # issue 的視角屬 Spec 面向
        self.assertEqual(s["i7-claude-review-standards"]["axis"], "standards")
        self.assertEqual(s["i7-claude-review-logic"]["axis"], "spec")

    def test_each_axis_fresh_context_and_not_merged(self):
        for name in ("i7-claude-review-standards", "i7-claude-review-logic"):
            task = plan_steps()[name]["task"]
            self.assertIn("全新的 context", task)
            self.assertIn("不與另一個面向合併或排序", task)

    def test_spec_axis_checks_requirements_and_evidence(self):
        task = plan_steps()["i7-claude-review-logic"]["task"]
        self.assertIn("驗收標準", task)
        self.assertIn("重跑", task)  # 驗證紅綠證據不是只看自述
        self.assertIn("只處理 #7", task)

    def test_standards_checklist_items(self):
        task = plan_steps()["i7-claude-review-standards"]["task"]
        self.assertIn("只透過 issue 約定的公開介面", task)
        self.assertIn("不 mock 自己的模組", task)
        self.assertIn("期望值來自獨立來源", task)
        self.assertIn("紅燈的失敗原因與預期行為吻合", task)
        self.assertIn("一個行為對應一組紅綠 commit", task)
        self.assertIn("code smell", task)
        self.assertIn("repo 規範優先", task)

    def test_find_schema_has_axis_and_checks(self):
        a = base_args()
        a.pop("dryRun")
        p = subprocess.run(["node", HARNESS, SCRIPT, json.dumps(a), json.dumps([build(EVIDENCE_OK), SPEC_OK, STD_OK])],
                           capture_output=True, text=True)
        find = json.loads(p.stdout)["schemas"][1]
        self.assertIn("axis", find["required"])
        self.assertIn("checks", find["required"])
        self.assertEqual(find["properties"]["axis"]["enum"], ["spec", "standards", "tester"])


@unittest.skipUnless(NODE, "需要 node")
class ReviewerAxesRunTest(unittest.TestCase):
    def test_results_reported_per_axis(self):
        spec = dict(SPEC_OK, findings=[{"file": "a.py", "issue": "缺邊界", "fix": "補", "severity": "minor"}])
        rc, out = run_real([build(EVIDENCE_OK), spec, STD_OK])
        self.assertEqual(rc, 0, out)
        r = out["result"]
        self.assertEqual([f["file"] for f in r["reviews"]["spec"]], ["a.py"])
        self.assertEqual(r["reviews"]["standards"], [])

    def test_failed_check_becomes_major_finding_and_triggers_fix(self):
        std = with_check(STD_OK, "no_internal_mock", False, "mock 了自己的 parser 模組")
        rc, out = run_real([build(EVIDENCE_OK), SPEC_OK, std, build(EVIDENCE_OK)])
        self.assertEqual(rc, 0, out)
        r = out["result"]
        major = [f for f in r["findings"] if f["severity"] == "major"]
        self.assertEqual(len(major), 1)
        self.assertIn("no_internal_mock", major[0]["issue"])
        self.assertIn("mock 了自己的 parser 模組", major[0]["issue"])
        self.assertIsNotNone(r["fix"])  # 進入 Fix（第四個 agent 呼叫）
        self.assertEqual(out["agentCalls"], 4)

    def test_missing_required_check_is_incomplete_and_skips_fix(self):
        std = without_check(STD_OK, "seam_only")
        rc, out = run_real([build(EVIDENCE_OK), SPEC_OK, std])
        self.assertEqual(rc, 0, out)
        self.assertIn("seam_only", out["result"]["reviewIncomplete"])
        self.assertEqual(out["agentCalls"], 3)  # 沒有進入 Fix

    def test_spec_missing_check_is_incomplete(self):
        spec = without_check(SPEC_OK, "evidence_verified")
        rc, out = run_real([build(EVIDENCE_OK), spec, STD_OK])
        self.assertIn("evidence_verified", out["result"]["reviewIncomplete"])


if __name__ == "__main__":
    unittest.main()
