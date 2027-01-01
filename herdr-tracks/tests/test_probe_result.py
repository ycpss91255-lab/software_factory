import unittest

import _paths
import lead_run


class ProbeEvidence(unittest.TestCase):
    def test_missing_probe_result_blocks_acceptance(self):
        results = []
        for axis, ids in (("spec", ("requirements_met", "evidence_verified", "single_event")),
                          ("standards", ("seam_only", "no_internal_mock", "independent_expected",
                                         "red_reason_match", "slice_pairs"))):
            checks = [{"id": key, "pass": True, "reason": "已核對", "needs_decision": "none"}
                      for key in ids]
            results.append(dict(axis=axis, findings=[], checks=checks))
        results.append(dict(axis="tester", findings=[], checks=[]))
        outcome = lead_run.review_outcome(results, need_rerun=False)
        self.assertFalse(outcome["ok"], "未提交反例結果卻通過驗收")
