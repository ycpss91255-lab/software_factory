import subprocess

from test_approve_in_process import ApprovalCase
import handoff
from test_policy_major_output import AuditDriver


def record(target):
    return dict(ts="2026-12-29T01:00:00Z", role="builder", action="escalate",
                target=target, basis="需要系統權限", options=["退回改寫", "上報權限需求"])


def reported(events):
    return [event for event in events if (handoff.parse(event) or {}).get("status") == "blocked"]


class Delivery(AuditDriver):
    def __init__(self, audit, outcome):
        super().__init__(audit)
        self.outcome = outcome
        self.events = []
        self.entries.extend([record("sudo ls"), record("sudo id")])

    def run(self, argv, **kw):
        if argv[:2] == ["claude", "-p"] and self.outcome:
            self.launches.append((self.running, argv[2]))
            outcome, self.outcome = self.outcome, None
            if isinstance(outcome, BaseException):
                raise outcome
            return subprocess.CompletedProcess(argv, outcome, "", "")
        if argv[:3] == ["gh", "issue", "comment"]:
            self.events.append(kw["input"])
        if argv[:3] == ["gh", "issue", "edit"] and "--add-label" in argv:
            self.events.append(argv[argv.index("--add-label") + 1])
        return super().run(argv, **kw)


class MajorAckTest(ApprovalCase):
    def batch(self, text):
        for target in ("sudo ls", "sudo id"):
            self.assertEqual(text.count(target), 1, text)
        self.assertIn("需要系統權限", text)

    def test_failed_launch_reports_batch_once_before_label_then_accepts_new_records(self):
        for outcome in (FileNotFoundError("claude"), 127):
            with self.subTest(outcome=repr(outcome)):
                tmp = self.scenario({})
                self.screen = Delivery(self.audit, outcome)
                rc, result = self.cli(tmp)
                self.assertEqual(len(self.screen.launches), 1)
                self.batch(self.screen.launches[0][1])
                self.assertEqual((rc, result["status"]), (2, "blocked"), result)
                events = self.screen.events
                reports = [event for event in reported(events) if "sudo ls" in event]
                self.assertEqual(len(reports), 1, events)
                report = reports[0]
                for value in ("sudo id", "需要系統權限", "退回改寫", "上報權限需求"):
                    self.assertIn(value, report)
                self.assertTrue({"needs-coordinator", "ready-for-human"}
                                .intersection(events[events.index(report) + 1:]), events)
                self.screen.entries.append(record("sudo whoami"))
                self.completed(tmp)
                self.assertEqual(len(self.screen.launches), 2)
                prompt = self.screen.launches[-1][1]
                self.assertEqual(prompt.count("sudo whoami"), 1)
                for target in ("sudo ls", "sudo id"):
                    self.assertNotIn(target, prompt)
                self.assertEqual([event for event in reported(events) if "sudo ls" in event or "sudo id" in event],
                                 [report])

    def test_interrupted_delivery_retries_once_then_survives_another_restart(self):
        tmp = self.scenario({})
        self.screen = Delivery(self.audit, KeyboardInterrupt())
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        self.assertEqual(len(self.screen.launches), 1)
        self.screen.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        self.completed(tmp)
        self.assertEqual(len(self.screen.launches), 2)
        for _, prompt in self.screen.launches:
            self.batch(prompt)
