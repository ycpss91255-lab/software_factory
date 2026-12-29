import re
import subprocess
from pathlib import Path

from test_approve_in_process import ApprovalCase
from test_major_ack import Delivery, record, reported
from test_policy_major_review import ReviewDriver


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


class FailedReviewLaunch(ReviewDriver):
    def __init__(self, audit, role, major):
        super().__init__(audit, role, major)
        self.tasks = {}

    def run(self, argv, **kw):
        out = super().run(argv, **kw)
        if argv[:2] == ["claude", "-p"] and len(self.launches) == 1:
            return subprocess.CompletedProcess(argv, 127, "", "")
        return out

    def drive(self, argv):
        name = argv[argv.index("--name") + 1]
        self.tasks.setdefault(name, set()).add(Path(argv[argv.index("--task-file") + 1]).read_text())
        return super().drive(argv)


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

    def test_failed_launch_during_review_reports_once_and_keeps_the_round(self):
        tmp = self.scenario({})
        self.screen = FailedReviewLaunch(self.audit, "review-spec", dict(record("sudo ls"), role="reviewer"))
        rc, result = self.cli(tmp)
        self.assertEqual((rc, result["status"]), (2, "blocked"), result)
        self.assertEqual(sum("sudo ls" in body for body in reported(self.screen.comments)), 1)
        self.completed(tmp)
        self.assertEqual(len(self.screen.launches), 1)
        self.assertEqual(sum("sudo ls" in body for body in reported(self.screen.comments)), 1)
        self.assertEqual([name for name, tasks in self.screen.tasks.items() if len(tasks) != 1], [])
        self.assertEqual(len([name for name in self.screen.tasks if "-review-" in name]), 3)
