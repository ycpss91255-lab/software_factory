from pathlib import Path
import unittest
from unittest.mock import patch

import _paths
import lead
import lead_run
from test_lead_resilience import FakeIO, URL
from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, record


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

    def test_compact_report_locates_omitted_records(self):
        reason = "可能是設定錯誤"
        targets = ["ls build", "ls dist"]
        body, box = self.report(reason, targets)
        self.assertNotIn(reason, body)
        self.assertNotIn(str(box), body)
        self.assertIn(".box/escalation-7.jsonl", body)
        self.assertRegex(body, r"(?:2|兩|二)\s*筆")
        saved = (box / "escalation-7.jsonl").read_text(encoding="utf-8")
        for target in targets:
            self.assertIn(target, saved)


class DeliveryEvidenceTest(ApprovalCase):
    def test_notification_alone_keeps_batch_pending(self):
        tmp = self.scenario({})
        self.screen = Delivery(self.audit, 127)
        response = {"status": "blocked", "session_message": "needs-coordinator #7 " + URL + "#issuecomment-9"}
        with patch.object(lead, "_escalate", return_value=response) as notify:
            _, result = self.cli(tmp)
        notify.assert_called_once()
        self.assertCountEqual([r["target"] for r in result.get("escalations", [])],
                              ["sudo ls", "sudo id"])
