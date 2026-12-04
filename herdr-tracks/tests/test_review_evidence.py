"""審查發現的重現證據閘門（#306）：以假 reviewer／tester 輸出經 Runner.verify 與 lead.run_issue 測試。

必須修正（blocker、major）的發現要附重現證據（指令、輸出摘要、執行時的 commit SHA，且 SHA 屬於本 PR）才擋；
缺任一項、SHA 不屬於本 PR、只貼結論沒有指令 → 降為建議，不擋。在 base 上同樣重現的發現記為既有問題，不擋，
列入最終交接留言待開後續 issue。程式只能檢查欄位與 SHA 歸屬，無法驗證輸出是否真實（列在未涵蓋）。
"""
import tempfile
import unittest

import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead  # noqa: E402
from test_lead import FakeIO as LeadFakeIO  # noqa: E402
from test_lead_run import FakeDrive, FakeIO, GOOD_BUILD, SNAP, finding, make, ok  # noqa: E402

PR_SHA = "a1b2c3d4e5f60718293a4b5c6d7e8f9012345678"
BASE_SHA = "0f1e2d3c4b5a69788796a5b4c3d2e1f00f1e2d3c"
OTHER_SHA = "9999999aaaaaaabbbbbbbcccccccdddddddeeeee"
SNAP_WITH_COMMIT = dict(SNAP, commits=[{"sha": PR_SHA, "subject": "docs(x): 說明（#7）", "body": "",
                                        "files": [{"path": "docs/a.md", "additions": 1, "deletions": 0}]}])
REPRO = {"command": "python3 -I x.py --edge", "output": "Traceback: KeyError 'k'", "sha": PR_SHA[:12]}


def bug(severity="major", repro=REPRO, base=None, file="a.py"):
    f = {"file": file, "issue": "邊界輸入崩潰", "fix": "補判斷", "severity": severity}
    if repro is not None:
        f["repro"] = repro
    if base is not None:
        f["base"] = base
    return f


def run(spec_findings=(), tester_findings=()):
    d = FakeDrive()
    d.on("builder", ok(GOOD_BUILD))
    d.on("review-spec", ok(finding("spec", spec_findings)))
    d.on("review-standards", ok(finding("standards")))
    d.on("tester", ok(finding("tester", tester_findings)))
    r, _, _ = make(tempfile.mkdtemp(), drive=d, io=FakeIO(snap=SNAP_WITH_COMMIT))
    return r.verify(7)


class EvidenceGateTest(unittest.TestCase):
    def test_full_evidence_with_pr_sha_still_blocks(self):
        res = run([bug()])
        self.assertEqual(res["review"], "return")
        self.assertIn("a.py", res["feedback"])

    def test_blocker_severity_with_evidence_blocks(self):
        self.assertEqual(run(tester_findings=[bug("blocker")])["review"], "return")

    def test_missing_evidence_is_downgraded(self):
        res = run([bug(repro=None)])
        self.assertEqual(res["review"], "pass")
        self.assertTrue(any("a.py" in s for s in res["suggestions"]))

    def test_empty_evidence_is_downgraded(self):
        self.assertEqual(run([bug(repro={"command": "", "output": "", "sha": ""})])["review"], "pass")

    def test_conclusion_only_without_command_is_downgraded(self):
        self.assertEqual(run([bug(repro=dict(REPRO, command="   "))])["review"], "pass")
        self.assertEqual(run([bug(repro=dict(REPRO, output=""))])["review"], "pass")

    def test_sha_from_another_pr_is_downgraded(self):
        res = run([bug(repro=dict(REPRO, sha=OTHER_SHA))])
        self.assertEqual(res["review"], "pass")
        self.assertTrue(any("不屬於本 PR" in s for s in res["suggestions"]))

    def test_too_short_or_non_hex_sha_is_downgraded(self):
        self.assertEqual(run([bug(repro=dict(REPRO, sha=PR_SHA[:6]))])["review"], "pass")
        self.assertEqual(run([bug(repro=dict(REPRO, sha="HEAD"))])["review"], "pass")

    def test_downgraded_suggestion_is_mentioned_when_returning_for_other_blocker(self):
        res = run([bug(), bug(repro=None, file="b.py")])
        self.assertEqual(res["review"], "return")
        self.assertIn("b.py", res["feedback"])
        self.assertIn("建議", res["feedback"])

    def test_minor_without_evidence_unchanged(self):
        self.assertEqual(run([bug("minor", repro=None)])["review"], "pass")


class PreExistingTest(unittest.TestCase):
    BASE = {"reproduces": True, "command": "python3 -I x.py --edge", "output": "Traceback: KeyError 'k'", "sha": BASE_SHA}

    def test_reproduced_on_base_does_not_block_and_is_recorded(self):
        res = run([bug(base=self.BASE)])
        self.assertEqual(res["review"], "pass")
        self.assertEqual(len(res["pre_existing"]), 1)
        self.assertIn("a.py", res["pre_existing"][0])
        self.assertIn(BASE_SHA[:7], res["pre_existing"][0])

    def test_base_claim_with_pr_sha_is_not_honored(self):
        res = run([bug(base=dict(self.BASE, sha=PR_SHA))])
        self.assertEqual(res["review"], "return")
        self.assertEqual(res.get("pre_existing", []), [])

    def test_base_claim_without_proof_is_not_honored(self):
        self.assertEqual(run([bug(base=dict(self.BASE, command=""))])["review"], "return")
        self.assertEqual(run([bug(base=dict(self.BASE, reproduces=False))])["review"], "return")

    def test_pre_existing_listed_in_final_handoff(self):
        item = "[spec] a.py: 邊界輸入崩潰（base 0f1e2d3 重現：python3 -I x.py --edge）"
        io = LeadFakeIO([{"gates_ok": True, "review": "pass", "pre_existing": [item]}])
        res = lead.run_issue(7, io)
        self.assertEqual(res["status"], "done")
        body = io.comments[-1]
        self.assertIn(item, body)
        self.assertIn("後續 issue", body)


if __name__ == "__main__":
    unittest.main()
