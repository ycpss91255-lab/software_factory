import re
import subprocess

from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, record, reported


class RejectedReport(Delivery):
    rejected = 0

    def run(self, argv, **kw):
        if argv[:3] == ["gh", "issue", "comment"] and reported([kw["input"]]) and not self.rejected:
            self.rejected += 1
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 422")
        return super().run(argv, **kw)


class RepeatedBatch(Delivery):
    def run(self, argv, **kw):
        out = super().run(argv, **kw)
        if argv[:2] == ["claude", "-p"] and len(self.launches) == 2:
            self.entries.extend([record("sudo ls"), record("sudo id")])
        return out


class MajorRetainTest(ApprovalCase):
    def test_batch_is_kept_when_the_launch_and_its_report_both_fail(self):
        tmp = self.scenario({})
        self.screen = RejectedReport(self.audit, 127)
        self.cli(tmp)
        self.completed(tmp)
        delivered = [event for event in reported(self.screen.events) if "sudo ls" in event]
        delivered += [prompt for _, prompt in self.screen.launches[1:]]
        self.assertEqual(len(delivered), 1, "啟動與上報都失敗後，重大紀錄沒有再交付")
        for target in ("sudo ls", "sudo id"):
            self.assertIn(target, delivered[0])
        self.assertEqual(self.screen.rejected, 1)

    def test_retried_batch_keeps_an_identifier_that_a_new_batch_does_not_share(self):
        tmp = self.scenario({})
        self.screen = RepeatedBatch(self.audit, KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        self.completed(tmp)
        self.assertEqual(len(self.screen.launches), 3, "中止的批次與新批次應各交付一次")
        first, retried, new = (set(re.findall(r"[\w.:-]+", prompt, re.ASCII)) for _, prompt in self.screen.launches)
        self.assertTrue((first & retried) - new, "重送的任務沒有可辨識的相同識別")
