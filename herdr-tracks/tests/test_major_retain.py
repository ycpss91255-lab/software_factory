import subprocess

from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, reported


class RejectedReport(Delivery):
    rejected = 0

    def run(self, argv, **kw):
        if argv[:3] == ["gh", "issue", "comment"] and reported([kw["input"]]) and not self.rejected:
            self.rejected += 1
            return subprocess.CompletedProcess(argv, 1, "", "HTTP 422")
        return super().run(argv, **kw)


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
