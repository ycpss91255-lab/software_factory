from pathlib import Path
import unittest

import _paths
import lead
import lead_run
from test_lead_resilience import FakeIO, URL
from test_major_ack import record


class EvidenceTest(unittest.TestCase):
    def report(self, reason, targets):
        io = FakeIO()
        io.box = Path(_paths.tmpdir()) / ".box"
        question = lead_run.format_major_launch_failure(reason, [record(t) for t in targets])
        lead._escalate(7, io, {"kind": "coordinator_decision", "question": question}, url=URL)
        self.assertEqual(len(io.comments), 1)
        return io.comments[0], io.box

    def test_command_words_preserve_both_records(self):
        targets = ["ls build", "grep 可能 notes.md"]
        body, _ = self.report("claude 啟動失敗", targets)
        for target in targets:
            self.assertIn(target, body)
