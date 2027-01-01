import inspect
import unittest

from test_lead_run import PASS_CHECKS, finding
import lead_run


EVIDENCE = ("evidence_verified", "red_reason_match", "slice_pairs")


def reviews(check_id, **fields):
    failed = {"pass": False, "reason": "需核對替換範圍", "needs_decision": "none", **fields}
    return [finding(axis, checks=[{**c, **failed} if c["id"] == check_id else c
                                  for c in PASS_CHECKS[axis]])
            for axis in ("spec", "standards")]


class ReviewChecks(unittest.TestCase):
    def test_check_severity(self):
        for check in EVIDENCE:
            with self.subTest(check=check):
                result = lead_run.review_outcome(reviews(check, severity="minor"))
                self.assertFalse(result["ok"])
                self.assertIn(check, result["feedback"])

        for fields, level in (({}, "major"), ({"severity": "blocker"}, "blocker"),
                              ({"severity": "major"}, "major")):
            with self.subTest(level=level, fields=fields):
                result = lead_run.review_outcome(reviews("no_internal_mock", **fields))
                self.assertFalse(result["ok"])
                self.assertIn(f"[{level}]", result["feedback"])
                self.assertIn("no_internal_mock", result["feedback"])

        result = lead_run.review_outcome(reviews("no_internal_mock", severity="minor"))
        self.assertTrue(result["ok"], result["feedback"])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["review_items"], [])
        self.assertTrue(any("no_internal_mock" in line and "需核對替換範圍" in line
                            for line in result["suggestions"]))

    def check_only_seam_returned(self, result):
        self.assertFalse(result["ok"])
        self.assertEqual([check for _, check, _ in result["problems"]], ["seam_only"])
        self.assertEqual([source for source, _ in result["review_items"]], ["standards:seam_only"])
        self.assertTrue(any("no_internal_mock" in line for line in result["suggestions"]))

    def test_minor_beside_return(self):
        spec, standards = reviews("no_internal_mock", severity="minor")
        failed = {"pass": False, "reason": "測試改用內部函式"}
        standards["checks"] = [{**c, **failed} if c["id"] == "seam_only" else c for c in standards["checks"]]
        self.check_only_seam_returned(lead_run.review_outcome([spec, standards]))

    def test_waiver_beside_return(self):
        head = "a" * 40
        spec, standards = reviews("no_internal_mock", severity="major")
        failed = {"pass": False, "reason": "測試改用內部函式"}
        standards["checks"] = [{**c, **failed} if c["id"] == "seam_only" else c for c in standards["checks"]]
        decision = {"id": "coordinator-7ae330d2bf", "kind": "approve", "by": "coordinator",
                    "summary": "本輪不修 no_internal_mock", "pr": 797, "head": head}
        params = inspect.signature(lead_run.review_outcome).parameters

        def outcome(**named):
            context = {"pr": 797, "head": head, "decisions": [{**decision, **named}]}
            return lead_run.review_outcome([spec, standards],
                                           **{k: v for k, v in context.items() if k in params})

        for named in ({}, {"checks": []}):
            with self.subTest(named=named):
                self.assertEqual([check for _, check, _ in outcome(**named)["problems"]],
                                 ["seam_only", "no_internal_mock"])
        self.check_only_seam_returned(outcome(checks=["no_internal_mock"]))

    def test_approve_waiver(self):
        head = "a" * 40
        decision = {"id": "coordinator-7ae330d2bf", "kind": "approve", "by": "coordinator",
                    "summary": "本輪不修 no_internal_mock", "pr": 797,
                    "head": head, "checks": ["no_internal_mock"]}

        def outcome(check="no_internal_mock", pr=797, sha=head, **changes):
            context = {"pr": pr, "head": sha, "decisions": [{**decision, **changes}]}
            params = inspect.signature(lead_run.review_outcome).parameters
            return lead_run.review_outcome(reviews(check, severity="major"),
                                           **{k: v for k, v in context.items() if k in params})

        for check in EVIDENCE:
            with self.subTest(check=check):
                self.assertFalse(outcome(check, checks=[check])["ok"])
        self.assertFalse(outcome(pr=798)["ok"])
        self.assertFalse(outcome(sha="b" * 40)["ok"])
        self.assertFalse(outcome(kind="return")["ok"])
        self.assertFalse(outcome("seam_only")["ok"])

        result = outcome()
        self.assertTrue(result["ok"], result["feedback"])
        self.assertEqual(result["problems"], [])
        self.assertEqual(result["review_items"], [])
        original = ("no_internal_mock", "major", "需核對替換範圍", decision["id"])
        self.assertTrue(any(all(value in line for value in original)
                            for line in result["suggestions"]))
