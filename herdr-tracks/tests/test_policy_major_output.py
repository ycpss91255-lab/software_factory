import json

import test_approve_in_process as fixtures


class AuditDriver(fixtures.Screens):
    def __init__(self, audit):
        super().__init__({})
        self.audit = audit
        self.entries = []
        self.reads = []
        self.running = 0

    def drive(self, argv):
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
        for index in range(3):
            if index == 2:
                self.screen.entries.append(dict(major, ts="2026-12-23T01:01:00Z"))
            rc, result = self.cli(tmp)
            self.assertEqual(rc, 4, result)
            self.assertFalse(self.screen.entries)
            self.assertFalse(self.screen.reads)
            output = json.dumps(result, ensure_ascii=False)
            self.assertNotIn("git status", output)
            self.assertNotIn("git commit -m skip", output)
            with self.subTest(step=index):
                self.assertEqual(output.count("sudo ls"), int(index != 1), output)
                if index != 1:
                    for value in (major["basis"], *major["options"]):
                        self.assertIn(value, output)
