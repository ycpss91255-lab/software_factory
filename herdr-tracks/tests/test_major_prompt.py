from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, record


class MajorPromptTest(ApprovalCase):
    def test_successful_batch_has_guard_and_distinguishable_repeated_records(self):
        tmp = self.scenario({})
        self.screen = Delivery(self.audit, 0)
        self.screen.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        self.assertEqual(len(self.screen.launches), 1)
        self.screen.entries.extend([record("sudo ls"), record("sudo id")])
        self.completed(tmp)
        self.assertEqual(len(self.screen.launches), 2)
        first, second = self.screen.launches
        for _, prompt in (first, second):
            for target in ("sudo ls", "sudo id"):
                self.assertEqual(prompt.count(target), 1)
            self.assertIn("禁止代為核准或送按鍵", prompt)
        self.assertNotEqual(first[1], second[1])
