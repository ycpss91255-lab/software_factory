import json

from test_lead_local_weekly import LocalCase


class ParallelCase(LocalCase):
    def parallel(self, reset, spec_limited=False, extra_poll=False):
        self.codex(50, age=60)
        self.claude(20)
        path = self.root / "settings/role_switch.json"
        data = json.loads(path.read_text())
        data["value"]["priority"]["acceptance"] = ["codex", "claude"]
        path.write_text(json.dumps(data))
        answer = self.answer

        def drive(argv):
            role, kind = self.calls[-1]
            if kind == "codex" and role in ("review-spec", "review-standards"):
                if role == "review-spec":
                    if self.calls.count((role, kind)) <= 1 + extra_poll:
                        return 5, json.dumps(dict(status="running", agent_status="working"))
                    if not spec_limited:
                        return answer(argv)
                return 3, json.dumps(dict(status="blocked", reason="quota", kind=kind,
                                          reset_at=reset, screen="You've hit your usage limit."))
            return answer(argv)

        self.answer = drive
        return self.cli(self.tmp)


class ParallelQuotaTest(ParallelCase):
    def check_spec(self, limited):
        rc, result = self.parallel(self.now + 5 * 86400, spec_limited=limited)
        self.assertEqual(rc, 0, (result, self.calls))
        self.assertEqual([k for r, k in self.calls if r == "review-spec"],
                         ["codex", "codex"] + (["claude"] if limited else []))
        self.assertEqual([k for r, k in self.calls if r == "review-standards"], ["codex", "claude"])
        self.assertEqual(self.screen.labels, [])

    def test_collect_running_spec(self):
        self.check_spec(False)

    def test_replace_only_after_own_limit(self):
        self.check_spec(True)
