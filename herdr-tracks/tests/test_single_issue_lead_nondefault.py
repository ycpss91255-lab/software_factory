import unittest

import _paths  # noqa: F401
from test_lead_run import GOOD_BODY
from test_single_issue_lead import lead_guard


class LeadNonDefaultTest(unittest.TestCase):
    def test_empty_references_use_body(self):
        self.assertIsNone(lead_guard("milestone/v1.0.0", []))

    def test_two_issues_in_body_refused(self):
        reason = lead_guard("milestone/v1.0.0", [], GOOD_BODY + "\nFixes #8\n")
        self.assertIn("每個 issue 各開一個 PR", reason or "")
