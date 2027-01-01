import unittest

from test_lead_run import ok
from test_patch_verdict import bind
from test_review_checks import reviews
from test_review_handoff_gate import GOOD, cmt
from test_round_restart_runner import Setup
from test_stale_verdict import RUNNING
from test_two_stage_review import FINAL_PASS, TWO, called
import lead_run


class WaiverReuseTest(unittest.TestCase):
    def verify_next_head(self, failed, repeat_final):
        s = Setup(resolved=TWO, patch_id_fn=lambda: "72d530d0613f")
        bind(s, "a" * 40)
        decision = ("coordinator 決定（2027-01-01）\n決定：本輪免修\n類型：approve\n"
                    "依據：https://example.test/7\n"
                    f"豁免檢查項：no_internal_mock（PR #12 @ {s.head}）\n\n"
                    "[decision:coordinator-7ae330d2bf]")
        s.io.issue_comment_records = lambda issue: [{"author": TWO["accounts"]["lead"], "body": decision}]
        s.drive.on("test-writer", ok({"status": "done", "summary": "紅燈", "blockers": [],
                                      "red_commits": ["a1b2c3d"], "approvals": []}))
        s.drive.on("review-final", ok(FINAL_PASS))
        if failed:
            s.drive.on("review-standards", ok(reviews("no_internal_mock", severity="major")[1]))
        first = s.r.verify(7)
        self.assertEqual(first.get("review"), "pass", first)
        self.assertEqual(any("coordinator-7ae330d2bf" in line and "no_internal_mock" in line
                             for line in first["suggestions"]), failed)
        s.r.sync_base(7, "請合併 origin/agent")
        s.head = "b" * 40
        if repeat_final:
            previous = cmt(dict(GOOD, head_sha="a" * 40, task_hash="final-r1"), author="fin-acct",
                           prose="## final-r1 最後把關")
            s.io.snap = dict(s.io.snap, comments=[previous])
        before = len(called(s))
        second = s.r.verify(7)
        return second, called(s)[before:]

    def test_only_used_waiver_requires_fresh_first_stage(self):
        for repeat_final in (False, True):
            with self.subTest(repeat_final=repeat_final):
                result, names = self.verify_next_head(False, repeat_final)
                self.assertEqual(result.get("review"), "pass", result)
                self.assertEqual(names, ["i7-claude-review-final-r2"] if repeat_final else [])

                result, names = self.verify_next_head(True, repeat_final)
                self.assertIn("i7-codex-review-standards-r2", names)
                self.assertEqual(result["review"], "return")
                self.assertIn("no_internal_mock", result["feedback"])

    def verify_next_head_before_final(self, failed):
        s = Setup(resolved=TWO, patch_id_fn=lambda: "72d530d0613f")
        bind(s, "a" * 40)
        decision = ("coordinator 決定（2027-01-01）\n決定：本輪免修\n類型：approve\n"
                    "依據：https://example.test/7\n"
                    f"豁免檢查項：no_internal_mock（PR #12 @ {s.head}）\n\n"
                    "[decision:coordinator-7ae330d2bf]")
        s.io.issue_comment_records = lambda issue: [{"author": TWO["accounts"]["lead"], "body": decision}]
        s.drive.on("test-writer", ok({"status": "done", "summary": "紅燈", "blockers": [],
                                      "red_commits": ["a1b2c3d"], "approvals": []}))
        s.drive.on("review-final", RUNNING, ok(FINAL_PASS))
        if failed:
            s.drive.on("review-standards", ok(reviews("no_internal_mock", severity="major")[1]))
        with self.assertRaises(lead_run.Waiting):
            s.r.verify(7)
        self.assertEqual(called(s)[-1], "i7-claude-review-final")
        s.head = "b" * 40
        before = len(called(s))
        second = s.r.verify(7)
        return second, called(s)[before:]

    def test_used_waiver_before_final_result_requires_fresh_first_stage(self):
        result, names = self.verify_next_head_before_final(False)
        self.assertEqual(result.get("review"), "pass", result)
        self.assertEqual(names, ["i7-claude-review-final-r2"])

        result, names = self.verify_next_head_before_final(True)
        self.assertIn("i7-codex-review-standards-r2", names)
        self.assertEqual(result["review"], "return")
        self.assertIn("no_internal_mock", result["feedback"])
