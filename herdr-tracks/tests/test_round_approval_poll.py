import json
import os
import unittest

import _paths  # noqa: F401
import approvals  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402
from test_tester_approvals import RUN_SCREEN  # noqa: E402

AXES = ("review-spec", "review-standards", "tester")
PROMPT_NOTICED_S = 60


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class TimedDrive(tlr.FakeDrive):
    def __init__(self, blocked_at, done_at=None, cmd="gh pr view 5"):
        super().__init__()
        self.now, self.blocked_at, self.done_at, self.cmd = 0, dict(blocked_at), dict(done_at or {}), cmd
        self.on("builder", tlr.ok(tlr.GOOD_BUILD))

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        if "builder" in name:
            return super().__call__(argv)
        self.calls.append(list(argv))
        axis = next(a for a in AXES if name.endswith(a))
        until = self.now + int(argv[argv.index("--poll-s") + 1])
        if self.blocked_at.get(axis, until + 1) <= until:
            self.now = max(self.now, self.blocked_at[axis])
            return 3, json.dumps({"status": "blocked", "reason": "approval_prompt", "hint": "h",
                                  "screen": RUN_SCREEN.format(cmd=self.cmd)}, ensure_ascii=False)
        if self.done_at.get(axis, until + 1) <= until:
            self.now = max(self.now, self.done_at[axis])
            return 0, json.dumps(tlr.ok(tlr.finding(axis.replace("review-", "")))[1], ensure_ascii=False)
        self.now = until
        return 5, '{"status": "running", "agent_status": "working"}'


class RoundPollTest(unittest.TestCase):
    def waiting(self, drive, tmp=None):
        r = tlr.make(tmp or _paths.tmpdir(), drive=drive)[0]
        with self.assertRaises(lead_run.Waiting) as cm:
            r.verify(7)
        return r, cm.exception

    def agents(self, w):
        return sorted(next(a for a in AXES if f"-{a} " in c) for c in w.approve_cmds)

    def test_a_prompt_is_reported_while_the_other_roles_are_still_working(self):
        for axis in AXES:
            with self.subTest(axis=axis):
                drive = TimedDrive({axis: 5})
                _, w = self.waiting(drive)
                self.assertEqual(w.reason, "blocked")
                self.assertEqual(self.agents(w), [axis])
                self.assertLessEqual(drive.now, PROMPT_NOTICED_S)

    def test_every_role_stopped_at_the_same_time_is_reported_together(self):
        drive = TimedDrive({"review-spec": 5, "review-standards": 5})
        _, w = self.waiting(drive)
        self.assertEqual(self.agents(w), ["review-spec", "review-standards"])
        self.assertLessEqual(drive.now, PROMPT_NOTICED_S)

    def test_a_prompt_is_reported_after_another_role_has_finished(self):
        drive = TimedDrive({"review-standards": 100}, done_at={"review-spec": 40})
        _, w = self.waiting(drive)
        self.assertEqual(self.agents(w), ["review-standards"])
        self.assertLessEqual(drive.now, 100 + PROMPT_NOTICED_S)

    def test_a_role_prompting_again_after_a_policy_rejection_is_reported_again(self):
        drive = TimedDrive({"review-standards": 5}, cmd="git push origin HEAD")
        tmp = _paths.tmpdir()
        r, w = self.waiting(drive, tmp)
        name = r.reviewer_name("standards")
        audit, keys = r.audit_file, []

        def herdr(*a):
            if a[:2] == ("agent", "list"):
                return {"result": {"agents": [{"name": name, "pane_id": "p9"}]}}
            if a[:2] == ("pane", "read"):
                return {"raw": w.detail}
            if a[:2] == ("pane", "send-keys"):
                keys.append(a[3])
            return {}
        ctx = {"worktree": r.wt_path, "box": r.box, "ws": r.ws}
        res = approvals.handle(approvals.policy.load(), "reviewer", "codex", name, ctx, r.cwd, herdr, audit)
        self.assertEqual((res["action"], keys), ("rejected", ["esc"]), res)
        with open(audit, encoding="utf-8") as f:
            self.assertEqual([json.loads(line)["action"] for line in f], ["rejected"])
        drive.blocked_at["review-standards"] = drive.now + 5
        started = drive.now
        _, again = self.waiting(drive, tmp)
        self.assertEqual(self.agents(again), ["review-standards"])
        self.assertLessEqual(drive.now - started, PROMPT_NOTICED_S)

    def test_all_roles_working_returns_running_within_the_poll_limit(self):
        drive = TimedDrive({})
        _, w = self.waiting(drive)
        self.assertEqual(w.reason, "running")
        self.assertGreaterEqual(drive.now, 400)
        self.assertLessEqual(drive.now, 480)


if __name__ == "__main__":
    unittest.main()
