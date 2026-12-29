import json

import test_approve_in_process as fixtures


class ReviewDriver(fixtures.Screens):
    def __init__(self, audit, role, major):
        super().__init__({})
        self.audit = audit
        self.role = role
        self.major = major
        self.role_polls = 0
        self.launches = []

    def run(self, argv, **kw):
        if argv[:2] == ["claude", "-p"]:
            self.launches.append((self.role_polls, argv[2]))
        return super().run(argv, **kw)

    def drive(self, argv):
        if argv[argv.index("--name") + 1].endswith("-" + self.role):
            self.role_polls += 1
            if self.role_polls == 1:
                with self.audit.open("a", encoding="utf-8") as stream:
                    print(json.dumps(self.major, ensure_ascii=False), file=stream)
            if self.role_polls <= 3:
                return 5, json.dumps({"status": "running", "agent_status": "working"})
        return super().drive(argv)


class MajorReviewTest(fixtures.ApprovalCase):
    def delivered_while_running(self, role):
        tmp = self.scenario({})
        major = dict(ts="2026-12-24T01:00:00Z", role="reviewer", type="command", action="escalate",
                     verdict="uncovered", rule="system", target="sudo ls", basis="需要系統權限",
                     options=["退回改寫", "上報權限需求"])
        major["class"] = "major"
        self.screen = ReviewDriver(self.audit, role, major)
        rc, result = self.cli(tmp)
        self.assertEqual([step for step, _ in self.screen.launches], [1])
        self.assertEqual(rc, 0, result)
        self.assertEqual(result["status"], "done")
        self.assertTrue(self.screen.reviewed)
        self.assertEqual(self.screen.role_polls, 4)
        output = self.screen.launches[0][1]
        self.assertEqual(output.count("sudo ls"), 1)
        for value in (major["basis"], *major["options"]):
            self.assertIn(value, output)

    def test_lead_receives_record_while_parallel_review_is_running(self):
        self.delivered_while_running("review-spec")

    def test_lead_receives_record_while_final_review_is_running(self):
        self.delivered_while_running("review-final")
