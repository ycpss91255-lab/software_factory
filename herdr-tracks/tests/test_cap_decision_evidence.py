from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, DECISION, CapScenario, lead_run
from test_lead_run import GOOD_BUILD, GOOD_EVIDENCE, ok
from test_red_by_tester_chain import chain_drive, names


class EvidenceRetryTest(CapScenario):
    def test_same_return_after_incomplete_evidence_cannot_review_unchanged_head(self):
        self.reach_cap()
        incomplete = ok(dict(GOOD_BUILD, evidence=dict(GOOD_EVIDENCE, green=False)))
        with mock.patch.object(test_cap_decision, "chain_drive", return_value=chain_drive(builder=[incomplete])):
            first = names(self.run_lead())
        self.assertIn(BUILDER, first)
        self.assertFalse(any("review-" in name or "-tester" in name for name in first), first)
        self.assertIsNone(lead_run.apply_decision(self.io, 7, DECISION))
        second = names(self.run_lead())
        self.assertFalse(any("review-" in name or "-tester" in name for name in second), second)
