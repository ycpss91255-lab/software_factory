import json
import subprocess
import time
from pathlib import Path
from unittest.mock import patch

import test_merge_proof_snapshot as history
from test_lead_auto_roles import AutoCase
from test_lead_run import ok
from test_red_by_tester_chain import WROTE, val


class ConfirmQuotaWaitTest(AutoCase):
    def setUp(self):
        super().setUp()
        self.update(90)
        settings = self.root / "settings"
        (settings / "role_test_writers.json").write_text(
            json.dumps(dict(key="role_test_writers", value="claude")))
        policy = json.loads((settings / "role_switch.json").read_text())
        policy["value"]["priority"] = dict(test_writers=["claude"])
        (settings / "role_switch.json").write_text(json.dumps(policy))
        self.h = history.MergeProofSnapshotTest()
        self.addCleanup(self.h.doCleanups)
        self.h.setUp()
        self.h.merge("a = 5\n")
        self.h.git("branch", "-m", "feat/7-demo")
        self.h.git("update-ref", "refs/remotes/origin/agent", "agent")
        self.head = self.h.git("rev-parse", "HEAD")
        self.real, self.fake = subprocess.run, self.screen.run
        self.gh = self.screen.gh
        self.screen.run, self.screen.gh = self.run_command, self.github
        self.start_time = self.now = int(time.time())
        self.attempts = []
        self.answer = self.stage

    def run_command(self, argv, **kw):
        if argv[0] == "git" and "fetch" not in argv:
            return self.real(argv, **kw)
        if any(str(arg).endswith("/worktree-add.sh") for arg in argv):
            wt = Path(self.tmp, "p_ws", "worktree", "7", "demo")
            wt.parent.mkdir(parents=True)
            wt.symlink_to(self.h.repo, target_is_directory=True)
        return self.fake(argv, **kw)

    def github(self, args, env):
        if args[:2] == ["pr", "list"]:
            return self.gh(args, env).replace("a" * 40, self.head)
        if args[:2] == ["pr", "view"]:
            return json.dumps(dict(json.loads(self.h.gh(*args)), number=12, state="OPEN",
                                   baseRefName="agent", headRefName="feat/7-demo"))
        if args[:2] == ["api", "graphql"]:
            return self.h.gh(*args)
        if args[0] == "api" and "/commits/" in args[1]:
            return self.h.gh(*[a.replace(self.screen.repo, "o/r") for a in args])
        return self.gh(args, env)

    def wait(self, seconds):
        super().wait(seconds)
        self.now += seconds
        self.assertLess(self.now, self.start_time + 600)

    def stage(self, argv):
        role, kind = self.calls[-1]
        if role == "builder":
            return self.screen.__class__.drive(self.screen, argv)
        if "Merge-Proof: " not in Path(val(argv, "--task-file")).read_text():
            return 0, json.dumps(ok(WROTE)[1])
        self.attempts.append((kind, self.now))
        if len(self.attempts) > 1:
            raise KeyboardInterrupt
        return 3, json.dumps(dict(status="blocked", reason="quota", kind=kind,
                                  reset_at=self.now + 60, screen="You've hit your usage limit."))

    def test_confirmation_waits_for_only_writer_and_resumes(self):
        outcome = None
        with patch("time.time", side_effect=lambda: self.now):
            try:
                outcome = self.cli(self.tmp, flags=(), wait_for_quota=True)
            except KeyboardInterrupt:
                pass
        self.assertEqual([kind for kind, _ in self.attempts], ["claude", "claude"], (self.calls, outcome))
        self.assertGreaterEqual(self.attempts[1][1] - self.attempts[0][1], 60)
