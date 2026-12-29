import json

import test_approve_in_process as fixtures


class AuditDriver(fixtures.Screens):
    def __init__(self, audit):
        super().__init__({})
        self.audit = audit
        self.entries = []
        self.reads = []
        self.running = 0

        self.launches = []
        self.interrupt = False
        self.workers = []

    def run(self, argv, **kw):
        if argv[:2] == ["claude", "-p"]:
            self.launches.append((self.running, argv[2]))
        return super().run(argv, **kw)

    def drive(self, argv):
        if self.interrupt and self.running == 1:
            self.interrupt = False
            raise KeyboardInterrupt
        if self.running <= 3 and not self.polls:
            self.workers.append(argv[argv.index("--name") + 1])
        if self.running >= 3:
            return super().drive(argv)
        self.running += 1
        with self.audit.open("a", encoding="utf-8") as stream:
            for entry in self.entries:
                print(json.dumps(entry, ensure_ascii=False), file=stream)
        self.entries.clear()
        return 5, json.dumps({"status": "running", "agent_status": "working"})

    def __call__(self, argv):
        if argv[:2] == ["pane", "read"]:
            self.reads.append(argv)
            return 0, "{}"
        return super().__call__(argv)


class MajorOutputTest(fixtures.ApprovalCase):
    def test_step_reports_each_major_record_once_without_pane(self):
        tmp = self.scenario({})
        self.screen = AuditDriver(self.audit)
        major = dict(ts="2026-12-23T01:00:00Z", role="builder", type="command", action="escalate",
                     verdict="uncovered", rule="system", target="sudo ls", basis="需要系統權限",
                     options=["退回改寫", "上報權限需求"])
        major["class"] = "major"
        self.screen.entries.extend([
            dict(role="builder", type="command", action="approved", target="git status", basis="政策允許"),
            major,
            dict(role="builder", type="command", action="rejected", target="git commit -m skip", basis="禁止直接提交"),
        ])
        self.screen.entries.append(dict(major, target="sudo id"))
        self.screen.interrupt = True
        with self.assertRaises(KeyboardInterrupt):
            self.cli(tmp)
        self.assertEqual([step for step, _ in self.screen.launches], [1])
        self.screen.entries.append(dict(major, ts="2026-12-23T01:01:00Z"))
        self.completed(tmp)
        self.assertEqual([step for step, _ in self.screen.launches], [1, 2])
        self.assertEqual(self.screen.workers, [self.screen.workers[0]] * 4)
        self.assertFalse(self.screen.entries)
        self.assertFalse(self.screen.reads)
        for step, output in self.screen.launches:
            self.assertNotIn("git status", output)
            self.assertNotIn("git commit -m skip", output)
            self.assertEqual(output.count("sudo ls"), 1)
            self.assertEqual(output.count("sudo id"), int(step == 1))
            for value in (major["basis"], *major["options"]):
                self.assertIn(value, output)
