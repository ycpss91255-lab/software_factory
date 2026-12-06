import hashlib
import io
import json
import os
import sys
import unittest
from contextlib import redirect_stdout
from unittest import mock

import _paths  # noqa: F401
import herdr_drive as hd  # noqa: E402
import lead_run  # noqa: E402
import test_lead_run as tlr  # noqa: E402

EDIT_SCREEN = """  Would you like to make the following edits?

  Description: Apply proposed file edits
  Destination:
  {dest}

› 1. Yes, proceed (y)
  2. Yes, and don't ask again for these files (a)
  3. No, and tell Codex what to do differently (esc)

  Press enter to confirm or esc to cancel
"""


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


if __name__ == "__main__":
    unittest.main()
