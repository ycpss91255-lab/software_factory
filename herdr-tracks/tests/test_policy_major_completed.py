import json

import test_approve_in_process as fixtures


class CompletingDriver(fixtures.Screens):
    def __init__(self, audit, entry):
        super().__init__({})
        self.audit = audit
        self.entry = entry

    def drive(self, argv):
        if not self.built:
            with self.audit.open("a", encoding="utf-8") as stream:
                print(json.dumps(self.entry, ensure_ascii=False), file=stream)
        return super().drive(argv)


class MajorCompletedTest(fixtures.ApprovalCase):
    def test_finished_step_still_reports_the_major_record_once(self):
        tmp = self.scenario({})
        entry = dict(ts="2026-12-23T01:00:00Z", role="builder", type="command", action="escalate",
                     verdict="uncovered", rule="system", target="sudo ls", basis="需要系統權限",
                     options=["退回改寫", "上報權限需求"])
        entry["class"] = "major"
        self.screen = CompletingDriver(self.audit, entry)
        rc, result = self.cli(tmp)
        self.assertEqual(rc, 0, result)
        self.assertTrue(self.screen.reviewed)
        output = json.dumps(result, ensure_ascii=False)
        self.assertEqual(output.count("sudo ls"), 1, output)
        for value in (entry["basis"], *entry["options"]):
            self.assertIn(value, output)
