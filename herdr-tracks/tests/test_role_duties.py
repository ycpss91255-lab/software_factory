import json
import os
from pathlib import Path
import subprocess
import sys
import unittest


ROOT = Path(__file__).resolve().parents[1]
WT = "/w/worktree/1/x"
USE = "python3 -I /w/.herdr-tracks/app/use"
DISPATCH = f"{USE}/coordinator.py dispatch --issue 1"
GH = "GH_TOKEN=$(gh auth token --user example-agent) gh"


class RoleDuties(unittest.TestCase):
    def hook(self, role, command):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS="/w",
                   HERDR_TRACKS_WORKTREE=WT, HERDR_TRACKS_BOX="/w/.box")
        if role:
            env["HERDR_TRACKS_ROLE"] = role
        data = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=WT,
                    tool_input={"command": command})
        return subprocess.run([sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                              env=env, input=json.dumps(data), capture_output=True, text=True)

    def policy(self, role, command, allowed):
        result = subprocess.run([sys.executable, "-I", ROOT / "shared/policy.py", "check-command",
                                 "--role", role, "--cwd", WT, "--worktree", WT,
                                 "--ws", "/w", "--box", "/w/.box", command],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (0, "allow") if allowed else (2, "deny"), result.stderr)

    def test_dispatch_requires_coordinator(self):
        for role in ("builder", "tester", "reviewer", "researcher", "test_writer"):
            with self.subTest(role=role, interface="policy"):
                self.policy(role, DISPATCH, False)
            with self.subTest(role=role, interface="hook"):
                result = self.hook(role, DISPATCH)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "coordinator|主控")
                self.assertRegex(result.stderr, "交|請|通知|回報|上報|轉派|委託")
        self.policy("coordinator", DISPATCH, True)
        self.assertEqual(self.hook("coordinator", DISPATCH).returncode, 0)

    def test_dispatch_cannot_bypass_role(self):
        for role, command in (("builder", "HERDR_TRACKS_ROLE=coordinator " + DISPATCH),
                              ("tester", "git status && " + DISPATCH),
                              ("reviewer", f"bash -c '{DISPATCH}'"), (None, DISPATCH)):
            with self.subTest(role=role, command=command):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "coordinator|主控|角色|ROLE")

    def test_product_commit_requires_builder(self):
        for command in ("git commit -m x", "git commit -m x -- herdr-tracks/shared/policy.py"):
            with self.subTest(command=command, interface="policy"):
                self.policy("lead", command, False)
            with self.subTest(command=command, interface="hook"):
                result = self.hook("lead", command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "builder|實作")
        commit = f"{USE}/commit_tdd.py --worktree {WT} --message-file /w/.box/i1-commit-msg.txt"
        for role, command in (("builder", commit), ("test_writer", commit),
                              ("lead", f"{USE}/lead_run.py --help"),
                              ("tester", "python3 -I -m unittest discover -s tests"),
                              ("reviewer", "git diff HEAD"), ("researcher", "git log -1")):
            with self.subTest(role=role):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_coordinator_delegates_issue_work(self):
        for command, owner in (
            (f"{GH} issue view 1 --json body", "lead|researcher|研究"),
            (f"{GH} pr diff 3", "lead|reviewer|審查"),
            ("echo x >> herdr-tracks/use/coordinator.py", "builder|實作|lead"),
            (f"{GH} pr merge 3 --merge && {GH} pr merge 2 --merge", "lead|admin"),
        ):
            with self.subTest(command=command, interface="policy"):
                self.policy("coordinator", command, False)
            with self.subTest(command=command, interface="hook"):
                result = self.hook("coordinator", command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, owner)
