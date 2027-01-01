import json
import time
import unittest

import _paths
import lead_run
from test_lead_merge_selection import MergeCase
from test_red_by_tester_chain import val


class MergeFailoverTest(MergeCase, unittest.TestCase):
    def dispatch(self, argv):
        if "test-writer" in val(argv, "--name") and not self.attempts:
            kind = val(argv, "--kind")
            self.attempts.append(kind)
            return 3, json.dumps(dict(status="blocked", reason="quota", kind=kind,
                                      reset_at=int(time.time()) + 5 * 86400, screen="You've hit your usage limit."))
        return super().dispatch(argv)

    def check_failover(self, stage):
        self.quota(90)
        try:
            stage()
        except (KeyboardInterrupt, lead_run.WorkerNeedsHuman):
            pass
        self.assertEqual(self.attempts, ["codex", "agy"])

    def test_conflict_reassigns_exhausted_writer(self):
        self.check_failover(self.conflict)

    def test_confirmation_reassigns_exhausted_writer(self):
        self.check_failover(self.confirmation)
