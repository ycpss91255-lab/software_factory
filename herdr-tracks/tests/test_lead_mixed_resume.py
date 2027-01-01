import json

from test_lead_weekly_release import ReleaseCase


class MixedResumeTest(ReleaseCase):
    roles = ("review-spec", "review-standards", "tester")

    def wait(self, seconds):
        super().wait(seconds)
        if "needs-coordinator" in self.screen.labels:
            self.polls += 1
            self.assertLess(self.polls, 12, self.calls)
            if self.polls == 1:
                self.assertFalse([r for r, _ in self.calls if r in self.roles])
                self.expire()

    def check_resume(self, kind, reset, snapshot=False):
        self.polls = 0
        self.policy(allow_unknown=[kind])
        path = self.root / "settings/role_switch.json"
        policy = json.loads(path.read_text())
        policy["value"]["priority"]["acceptance"] = ["codex", kind]
        path.write_text(json.dumps(policy))
        if snapshot:
            stats = {name: dict(remaining=None if name == kind else 1, logged_in=True, approval=True)
                     for name in ("agy", "claude", "codex")}
            (self.root / "weekly-quota.json").write_text(json.dumps(stats))
        else:
            self.codex(99)
            if kind == "agy":
                self.claude(99)
            else:
                self.exhausted("agy")
        if reset:
            self.exhausted(kind)
            self.expire = lambda: self.exhausted(kind, -60)
        else:
            self.limit(kind, 60)
            self.expire = lambda: self.limit(kind, 3660)
        answer = self.answer

        def running_once(argv):
            role, agent = self.calls[-1]
            if role in self.roles and self.calls.count((role, agent)) == 1:
                return 5, json.dumps(dict(status="running", agent_status="working"))
            return answer(argv)

        self.answer = running_once
        rc, result = self.cli(self.tmp, wait_for_quota=True)
        self.assertGreater(self.polls, 0)
        self.assertCountEqual([(r, k) for r, k in self.calls if r in self.roles],
                              [(r, kind) for r in self.roles] * 2)
        self.assertEqual(rc, 0, result)
        self.assertEqual(self.screen.labels.count("needs-coordinator"), 1)

    def test_local_agy_reset(self):
        self.check_resume("agy", reset=True)

    def test_local_agy_hour(self):
        self.check_resume("agy", reset=False)

    def test_snapshot_agy_reset(self):
        self.check_resume("agy", reset=True, snapshot=True)

    def test_snapshot_agy_hour(self):
        self.check_resume("agy", reset=False, snapshot=True)

    def test_local_claude_hour(self):
        self.check_resume("claude", reset=False)
