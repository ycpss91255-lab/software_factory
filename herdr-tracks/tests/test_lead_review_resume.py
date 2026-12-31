import json

from test_lead_weekly_release import ReleaseCase


class ReviewResumeTest(ReleaseCase):
    roles = ("review-spec", "review-standards")

    def wait(self, seconds):
        super().wait(seconds)
        if seconds == 30 and "needs-coordinator" in self.screen.labels:
            self.polls += 1
            self.assertLess(self.polls, 12, self.calls)
            if self.polls == 1:
                self.expire()

    def check_resume(self, expire):
        self.expire = expire
        self.polls = 0
        self.policy(allow_unknown=["agy"])
        self.codex(99)
        self.claude(99)
        answer = self.answer

        def running_once(argv):
            role, kind = self.calls[-1]
            if role in self.roles and self.calls.count((role, kind)) == 1:
                return 5, json.dumps(dict(status="running", agent_status="working"))
            return answer(argv)

        self.answer = running_once
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertGreater(self.polls, 0)
        self.assertCountEqual([(r, k) for r, k in self.calls if r in self.roles],
                              [(r, "agy") for r in self.roles] * 2)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)

    def test_both_reviewers_resume_at_reset(self):
        self.exhausted("agy")
        self.check_resume(lambda: self.exhausted("agy", -60))

    def test_both_reviewers_resume_after_hour_without_reset(self):
        self.limit("agy", 60)
        self.check_resume(lambda: self.limit("agy", 3660))
