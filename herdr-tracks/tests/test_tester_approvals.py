import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import approvals  # noqa: E402
import herdr_drive as hd  # noqa: E402
import lead  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402
import test_session_message as tsm  # noqa: E402

EDIT_SCREEN = """  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  {dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""

RUN_SCREEN = """  Would you like to run the following command?

  Environment: local

  Reason: 驗收需要執行這個指令嗎？

  $ {cmd}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for commands that start with `{cmd}` (p)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


def setUpModule():
    from init_helpers import fake_gh_login
    fake_gh_login()


class ResumedBlockedDriveTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        os.makedirs(self.box)
        self.name = "i7-codex-tester"
        self.task = os.path.join(self.box, f"{self.name}.task.md")
        self.schema = os.path.join(self.box, f"{self.name}.schema.json")
        with open(self.task, "w", encoding="utf-8") as f:
            f.write("task")
        with open(self.schema, "w", encoding="utf-8") as f:
            json.dump({"type": "object"}, f)
        h = hashlib.sha256(("task" + json.dumps({"type": "object"}, sort_keys=True)).encode()).hexdigest()[:16]
        self.result = os.path.join(self.box, f"{self.name}.{h}.result.json")
        with open(os.path.join(self.box, f"{self.name}.state.json"), "w") as f:
            json.dump({"hash": h, "phase": "submitted", "fixes": 0}, f)

    def drive(self, status, poll="0"):
        prompts = []

        def fake_herdr(*a, **k):
            if a[:2] == ("agent", "prompt"):
                prompts.append(a)
            if a[:2] == ("agent", "wait"):
                return {"result": {"agent": {"agent_status": status}}}
            return {}
        argv = ["herdr_drive.py", "--name", self.name, "--task-file", self.task, "--schema-file", self.schema,
                "--tab", "i7", "--kind", "codex", "--box", self.box, "--cwd", self.tmp, "--poll-s", poll]
        out, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=fake_herdr), \
                mock.patch.object(hd, "agent_status", return_value=status), \
                mock.patch.object(hd, "screen", return_value=EDIT_SCREEN.format(dest=self.result)), \
                mock.patch.object(hd, "box_in_worktree", return_value=False), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out):
            try:
                hd.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(out.getvalue().strip().splitlines()[-1]), prompts

    def test_poll_zero_reports_blocked_agent(self):
        code, data, prompts = self.drive("blocked")
        self.assertEqual(code, 3, data)
        self.assertEqual(data["reason"], "approval_prompt", data)
        self.assertEqual(prompts, [])

    def test_poll_zero_working_agent_still_running(self):
        code, data, _ = self.drive("working")
        self.assertEqual(code, 5, data)


def blocked(dest):
    return 3, json.dumps({"status": "blocked", "reason": "approval_prompt", "hint": "h",
                          "screen": EDIT_SCREEN.format(dest=dest)}, ensure_ascii=False)


class BlockedRoundDrive(tlr.FakeDrive):
    def __init__(self, blocked_axes):
        super().__init__()
        self.blocked_axes = set(blocked_axes)
        self.on("builder", tlr.ok(tlr.GOOD_BUILD))

    def __call__(self, argv):
        name = argv[argv.index("--name") + 1]
        if "builder" in name:
            return super().__call__(argv)
        self.calls.append(list(argv))
        if any(name.endswith(ax) for ax in self.blocked_axes):
            return blocked(f"/box/{name}.0123456789abcdef.result.json")
        return 5, '{"status": "running", "agent_status": "working"}'


class BlockedRoundTest(unittest.TestCase):
    def setUp(self):
        self.tmp = _paths.tmpdir()

    def waiting(self, blocked_axes):
        r, _, _ = tlr.make(self.tmp, drive=BlockedRoundDrive(blocked_axes))
        with self.assertRaises(lead_run.Waiting) as cm:
            r.verify(7)
        return r, cm.exception

    def test_tester_prompt_surfaces_while_reviewer_stays_blocked(self):
        r, w = self.waiting({"review-spec", "tester"})
        tester = next(s for s in r.steps() if s["role"] == "tester")
        cmds = getattr(w, "approve_cmds", None) or []
        self.assertEqual(w.reason, "blocked")
        self.assertTrue(any(f"--agent {tester['name']} " in c and "--role tester" in c for c in cmds), cmds)
        self.assertIn(f"--agent {r.reviewer_name('spec')} ", w.approve_cmd)

    def test_every_blocked_role_gets_its_own_approve_cmd(self):
        r, w = self.waiting({"review-spec", "review-standards", "tester"})
        cmds = getattr(w, "approve_cmds", None) or []
        for s in r.steps():
            if s["role"] == "coding":
                continue
            role = "tester" if s["role"] == "tester" else "reviewer"
            self.assertEqual(sum(f"--agent {s['name']} " in c and f"--role {role}" in c for c in cmds), 1, (s, cmds))

    def test_only_tester_blocked_surfaces_tester(self):
        r, w = self.waiting({"tester"})
        tester = next(s for s in r.steps() if s["role"] == "tester")
        self.assertIn(f"--agent {tester['name']} ", w.approve_cmd)
        self.assertIn("--role tester", w.approve_cmd)


class TesterApprovalAuditTest(unittest.TestCase):
    AGENT = "i7-codex-tester"
    HASH = "0123456789abcdef"

    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, ".worktree", "fix-7-demo")
        os.makedirs(self.box)
        os.makedirs(self.wt)
        with open(os.path.join(self.box, f"{self.AGENT}.state.json"), "w") as f:
            json.dump({"hash": self.HASH, "phase": "submitted", "fixes": 0}, f)
        self.audit = os.path.join(self.box, "approvals-7.jsonl")

    def handle(self, dest):
        keys = []

        def herdr(*a):
            if a[:2] == ("agent", "list"):
                return {"result": {"agents": [{"name": self.AGENT, "pane_id": "p9"}]}}
            if a[:2] == ("pane", "read"):
                return {"raw": EDIT_SCREEN.format(dest=dest)}
            if a[:2] == ("pane", "send-keys"):
                keys.append(a[3])
            return {}
        ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws}
        res = approvals.handle(approvals.policy.load(), "tester", "codex", self.AGENT, ctx, self.tmp, herdr, self.audit)
        with open(self.audit, encoding="utf-8") as f:
            entries = [json.loads(ln) for ln in f if ln.strip()]
        return res, keys, entries

    def test_tester_own_result_edit_approved_and_audited(self):
        res, keys, entries = self.handle(os.path.join(self.box, f"{self.AGENT}.{self.HASH}.result.json"))
        self.assertEqual((res["action"], keys), ("approved", ["y"]), res)
        self.assertEqual([(e["role"], e["type"], e["action"]) for e in entries], [("tester", "edit", "approved")])

    def test_tester_other_agent_result_rejected_and_audited(self):
        for other in ("i7-codex-builder", "i7-codex-review-spec", "i7-claude-tester"):
            res, keys, entries = self.handle(os.path.join(self.box, f"{other}.{self.HASH}.result.json"))
            self.assertEqual((res["action"], keys), ("rejected", ["esc"]), (other, res))
            self.assertEqual((entries[-1]["role"], entries[-1]["action"], entries[-1]["rule"]),
                             ("tester", "rejected", "control_file"), other)

    def test_tester_other_round_result_rejected(self):
        res, keys, _ = self.handle(os.path.join(self.box, f"{self.AGENT}.ffffffffffffffff.result.json"))
        self.assertEqual((res["action"], keys), ("rejected", ["esc"]), res)

    def test_acceptance_tester_worktree_and_box_file_edits_rejected(self):
        for dest in (os.path.join(self.wt, "calc.py"), os.path.join(self.wt, "tests", "test_calc.py"),
                     os.path.join(self.box, "notes.md"), os.path.join(self.box, "replay", "notes.md")):
            res, keys, entries = self.handle(dest)
            self.assertEqual((res["action"], keys), ("rejected", ["esc"]), (dest, res))
            self.assertEqual((entries[-1]["role"], entries[-1]["action"], entries[-1]["rule"]),
                             ("tester", "rejected", "role"), dest)

    def test_acceptance_tester_own_comment_edit_approved(self):
        res, keys, _ = self.handle(os.path.join(self.box, f"{self.AGENT}.{self.HASH}.comment.md"))
        self.assertEqual((res["action"], keys), ("approved", ["y"]), res)


class AcceptanceTesterShellWriteTest(unittest.TestCase):
    AGENT = TesterApprovalAuditTest.AGENT
    HASH = TesterApprovalAuditTest.HASH
    SKILL = "/opt/skill/herdr-tracks"
    setUp = TesterApprovalAuditTest.setUp

    def run_cmd(self, cmd, role="tester"):
        keys = []

        def herdr(*a):
            if a[:2] == ("agent", "list"):
                return {"result": {"agents": [{"name": self.AGENT, "pane_id": "p9"}]}}
            if a[:2] == ("pane", "read"):
                return {"raw": RUN_SCREEN.format(cmd=cmd)}
            if a[:2] == ("pane", "send-keys"):
                keys.append(a[3])
            return {}
        ctx = {"worktree": self.wt, "box": self.box, "ws": self.ws}
        res = approvals.handle(approvals.policy.load(), role, "codex", self.AGENT, ctx, self.wt, herdr, self.audit)
        return res, keys

    def test_acceptance_tester_shell_writes_to_worktree_or_box_rejected(self):
        for cmd in (f"git worktree add --detach {self.ws}/.worktree/verify 2bb2671b330926a8a42ef2bcf44f522998d47dfe",
                    "git checkout -- calc.py", "git restore calc.py", "git stash", "git add calc.py",
                    "git commit -m wip", "git reset --hard HEAD~1", "git clean -fd", "touch calc.py",
                    f"tee {self.box}/notes.md", f"mkdir {self.box}/replay/mine",
                    f"python3 -I {self.SKILL}/use/commit_tdd.py --worktree {self.wt} --message-file {self.box}/m.txt"):
            with self.subTest(cmd=cmd):
                res, keys = self.run_cmd(cmd)
                self.assertEqual((res["action"], keys), ("rejected", ["esc"]), res)

    def test_acceptance_tester_replay_review_and_comment_still_allowed(self):
        for cmd in (f"python3 -I {self.SKILL}/tools/accept.py --replay --worktree {self.wt} --branch fix/7-demo "
                    f"--base origin/agent --box {self.box}",
                    "git status", "git diff origin/agent...HEAD",
                    f"GH_TOKEN=$(gh auth token --user tst) gh pr comment 5 --body-file {self.box}/{self.AGENT}.{self.HASH}.comment.md"):
            with self.subTest(cmd=cmd):
                res, keys = self.run_cmd(cmd)
                self.assertEqual((res["action"], keys), ("approved", ["y"]), res)

    def test_other_write_roles_keep_their_shell_writes(self):
        for role, cmd in (("test_writer", "git add tests/test_calc.py"), ("builder", "git checkout -- calc.py"),
                          ("builder", "touch calc.py"), ("lead", "git commit -m wip"), ("lead", f"tee {self.box}/notes.md")):
            with self.subTest(role=role, cmd=cmd):
                res, keys = self.run_cmd(cmd, role)
                self.assertEqual((res["action"], keys), ("approved", ["y"]), res)


class LeadPromptTest(unittest.TestCase):
    def test_prompt_tells_lead_to_run_every_approve_cmd(self):
        p = lead.prompt(7, "/c.toml", cmd="python3 lead_run.py --issue 7")
        self.assertIn("approve_cmds", p)


class MainWaitingOutputTest(unittest.TestCase):
    def test_stdout_lists_every_approve_cmd(self):
        tmp = _paths.tmpdir()
        cfg = os.path.join(tmp, "c.toml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(tsm.BASE_CFG % '[workspace]\ndefault_branch="main"\n')
        cmds = ["python3 -I approvals.py handle --agent i7-claude-review-spec --role reviewer",
                "python3 -I approvals.py handle --agent i7-claude-tester --role tester"]

        def fake_run(issue, io_, *a, **k):
            raise lead_run.Waiting("blocked", "scr", cmds[0], approve_cmds=cmds)
        out = io.StringIO()
        with mock.patch.object(lead_run, "src_trust_block", return_value=None), \
                mock.patch.object(lead_run.Runner, "bind", lambda self, io_: None), \
                mock.patch.object(lead_run.lead, "run_issue_safe", fake_run), \
                redirect_stdout(out), mock.patch.object(sys, "stderr", io.StringIO()):
            tsm.complete_marker(tmp + "/p_ws")
            rc = lead_run.main(["--config", cfg, "--issue", "7", "--slug", "demo", "--ws", tmp + "/p_ws", "--cwd", tmp,
                                "--no-behavior"], run=lambda *a, **k: (0, "main", ""))
        data = json.loads(out.getvalue().splitlines()[0])
        self.assertEqual(rc, 4)
        self.assertEqual(data["approve_cmd"], cmds[0])
        self.assertEqual(data["approve_cmds"], cmds)


if __name__ == "__main__":
    unittest.main()
