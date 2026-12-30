import unittest

import _paths  # noqa: F401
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
