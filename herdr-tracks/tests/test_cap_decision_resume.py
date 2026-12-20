from unittest import mock

import test_cap_decision
from test_cap_decision import BUILDER, CapScenario, lead_run
from test_red_by_tester_chain import chain_drive, names
from test_stale_verdict import RUNNING


class InterruptedCapFixTest(CapScenario):
    def test_rerun_while_the_fix_is_still_running_resumes_the_fix_before_review(self):
        self.reach_cap()
        drives = []

        def running():
            drives.append(chain_drive(builder=[RUNNING]))
            return drives[-1]

        with mock.patch.object(test_cap_decision, "chain_drive", running):
            try:
                self.run_lead()
                waited = False
            except lead_run.Waiting:
                waited = True
        first = names(drives[0])
        self.assertTrue(waited, first)
        self.assertEqual(first[-1], BUILDER, first)
        self.assertTrue(all("test-writer" in name for name in first[:-1]), first)
        drive = self.run_lead(push="c" * 40)
        order = names(drive)
        self.assertEqual(order[:1], [BUILDER], order)
        reviews = [name for name in order if "review-spec" in name]
        self.assertEqual(len(reviews), 1, order)
        self.assertIn("c" * 12, drive.tasks[reviews[0]][0])
