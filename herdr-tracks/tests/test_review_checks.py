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
