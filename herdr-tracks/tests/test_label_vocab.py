"""label 詞彙（#237）：上報原因 → 標籤的單一對應表、舊標籤相容讀取、lead 依原因套用。全部用假 io，不連 GitHub。"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(__file__))
import _paths  # noqa: F401  (shared、init、use 加入 sys.path，#287)
import lead  # noqa: E402
import report  # noqa: E402
from test_lead import BAD, OK, FakeIO  # noqa: E402
from test_report import URL, esc  # noqa: E402

LEGACY = report.LEGACY_LABELS[0]
SEAM = {"kind": "seam_change", "question": "Test seams 缺漏", "options": [{"name": "A", "impact": "x"}], "recommendation": "A"}
CHOICE = {"kind": "scope", "question": "是否放寬範圍？", "options": [{"name": "A", "impact": "x"}], "recommendation": "A"}


def labels(io):
    return [x[1] for x in io.log if isinstance(x, tuple) and x[0] == "label"]


class MappingTest(unittest.TestCase):
    def test_each_reason_maps_to_its_label(self):
        self.assertEqual(report.label_for(esc()), "needs-decision")
        self.assertEqual(report.label_for(esc(decision_kind="seam_change")), "needs-info")
        self.assertEqual(report.label_for(esc(kind="unrecoverable")), "ready-for-human")
        self.assertEqual(report.label_for(esc(kind="cross_issue_conflict", other_issue=8)), "needs-decision")

    def test_every_kind_has_a_label_in_the_vocabulary(self):
        for kind in report.KINDS:
            self.assertIn(report.label_for({"kind": kind}), report.ESCALATION_LABELS)

    def test_table_is_the_single_source_of_the_vocabulary(self):
        self.assertEqual(set(report.REASON_LABELS.values()), set(report.ESCALATION_LABELS))
        self.assertEqual(report.ESCALATION_LABELS, ("needs-decision", "needs-info", "ready-for-human", "needs-coordinator"))

    def test_status_labels_include_triage_and_the_legacy_label(self):
        self.assertEqual(set(report.STATUS_LABELS), {"needs-triage", *report.ESCALATION_LABELS, LEGACY})

    def test_legacy_label_is_read_as_needs_decision(self):
        self.assertEqual(report.canonical_label(LEGACY), "needs-decision")
        for name in ("needs-info", "ready-for-human", "bug"):
            self.assertEqual(report.canonical_label(name), name)

    def test_notify_and_plan_use_the_mapped_label(self):
        e = esc(kind="unrecoverable")
        self.assertEqual(report.format_notify(e), f"ready-for-human #7 {URL}")
        self.assertEqual(report.escalation_plan(e)["add_label"], "ready-for-human")

    def test_reply_plan_removes_the_label_of_that_escalation(self):
        r = {"issue": 7, "decision_id": "d1", "chosen": "B", "decided_by": "owner", "url": URL, "label": "needs-info"}
        self.assertEqual(report.reply_plan(r)["remove_label"], "needs-info")
        self.assertEqual(report.reply_plan({**r, "label": LEGACY})["remove_label"], "needs-decision")
        with self.assertRaises(ValueError):
            report.reply_plan({**r, "label": "bug"})

    def test_notify_lines_are_not_a_completion_status_except_needs_decision(self):
        self.assertIsNone(report.parse_report(f"needs-info #7 {URL}"))


class LeadAppliesTest(unittest.TestCase):
    def test_gate_failure_over_the_limit_is_needs_coordinator(self):
        io = FakeIO([BAD])
        lead.run_issue(7, io, max_failures=0)
        self.assertEqual(labels(io), ["needs-coordinator"])

    def test_seam_gap_is_needs_info(self):
        io = FakeIO([{**OK, "decision": SEAM}])
        r = lead.run_issue(7, io)
        self.assertEqual(r["status"], "needs-decision")
        self.assertEqual(labels(io), ["needs-info"])

    def test_choice_is_needs_decision(self):
        io = FakeIO([{**OK, "decision": CHOICE}])
        lead.run_issue(7, io)
        self.assertEqual(labels(io), ["needs-decision"])

    def test_conflict_is_needs_decision(self):
        io = FakeIO([{**OK, "conflict": 8}])
        lead.run_issue(7, io)
        self.assertEqual(labels(io), ["needs-decision"])

    def test_the_legacy_label_counts_as_needs_decision_when_deduping(self):
        from test_lead_dedupe import DedupeIO
        io = DedupeIO([{**OK, "decision": CHOICE}], labels={LEGACY})
        lead.run_issue(7, io)
        self.assertEqual(labels(io), [])


if __name__ == "__main__":
    unittest.main()
