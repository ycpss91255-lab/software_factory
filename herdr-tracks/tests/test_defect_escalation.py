import re
import unittest
from pathlib import Path

import _paths  # noqa: F401
import coordinator
import report
from test_report import esc


def release_request(**fields):
    return esc(
        decision_kind="side_effect",
        question="只改測試資料也會重新發布映像，是否同意發布？",
        options=[{"name": "發布", "impact": "更新映像"}, {"name": "暫停", "impact": "保留舊版"}],
        recommendation="暫停",
        **fields,
    )


class DefectEscalationTest(unittest.TestCase):
    def test_relay_requires_defect_assessment_for_release_side_effect(self):
        line = report.format_notify(esc())
        lookup = {"keywords": ["映像"], "sources": {"references": 3, "issues": 5}, "hits": []}
        preference = "映像名稱要用長版還是短版？"
        self.assertIn(preference, coordinator.relay_to_user(line, question=preference, lookup=lookup))
        with self.assertRaisesRegex(ValueError, "缺陷|is_defect"):
            coordinator.relay_to_user(line, question=release_request()["question"], lookup=lookup)

    def test_decision_request_includes_defect_issue(self):
        request = release_request(is_defect=True, defect_issue=42)
        self.assertRegex(report.format_decision_request(request, "2026-12-31"), r"#42(?!\d)")

    def test_side_effect_requires_defect_assessment(self):
        self.assertEqual(report.validate_escalation(esc()), [])
        self.assertEqual(report.validate_escalation(release_request(is_defect=False)), [])
        errors = report.validate_escalation(release_request())
        self.assertRegex(" ".join(errors), "缺陷|is_defect")

    def test_defect_requires_tracking_issue(self):
        complete = release_request(is_defect=True, defect_issue=42)
        self.assertEqual(report.validate_escalation(complete), [])
        errors = report.validate_escalation(release_request(is_defect=True))
        self.assertRegex(" ".join(errors), "(?i)issue|編號")

    def test_defect_requires_tracking_issue_for_every_decision_kind(self):
        for kind in (None, "scope_change", "seam_change"):
            with self.subTest(decision_kind=kind):
                self.assertEqual(report.validate_escalation(esc(decision_kind=kind)), [])
                complete = esc(decision_kind=kind, is_defect=True, defect_issue=42)
                self.assertEqual(report.validate_escalation(complete), [])
                errors = report.validate_escalation(esc(decision_kind=kind, is_defect=True))
                self.assertRegex(" ".join(errors), "(?i)issue|編號")

    def test_defect_rejects_values_that_are_not_issue_numbers(self):
        for value in ("待開", True, 0):
            with self.subTest(defect_issue=value):
                errors = report.validate_escalation(release_request(is_defect=True, defect_issue=value))
                self.assertRegex(" ".join(errors), "(?i)issue|編號")


class CoordinatorInstructionsTest(unittest.TestCase):
    def test_defect_workflow_before_reporting(self):
        root = Path(__file__).resolve().parents[2]
        guide = root / "skills/tdd-workflow/references/coordinator.md"
        sections = re.split(r"(?m)^#{1,3} ", guide.read_text(encoding="utf-8"))
        workflow = re.compile(
            r"根因.*?(?:判斷|判定|確認).*?缺陷.*?(?:查重|重複|既有|已有)"
            r".*?(?:開|建立|新增)\s*issue.*?(?:派工|分派).*?(?:回報|告知|上報).*?使用者",
            re.S | re.I,
        )
        self.assertTrue(any(workflow.search(section) for section in sections),
                        "缺少從查根因、判斷缺陷、查重、開 issue、派工到回報使用者的流程")

    def test_defect_assessment_is_marked_as_enforced(self):
        root = Path(__file__).resolve().parents[2]
        guide = root / "skills/tdd-workflow/references/coordinator.md"
        lines = guide.read_text(encoding="utf-8").splitlines()
        self.assertTrue(any(all(word in line for word in ("缺陷", "上報", "強制")) for line in lines),
                        "缺少以「強制」標明上報須判斷缺陷的規則")
