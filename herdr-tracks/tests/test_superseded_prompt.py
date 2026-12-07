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
from test_collapsed_command_prompt import GH_H10  # noqa: E402

TRUST = "Quick safety check: Is this a project you created or one you trust?\n  1. Yes, I trust this folder\n  2. No, exit"
OLD = "0123456789abcdef"
BLOCKED = json.dumps({"error": {"code": "agent_blocked", "message": "agent is blocked"}, "id": "cli:agent:prompt"})


class PromptDrive:
    def __init__(self, screen, blocked=True, esc_clears=True):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        os.makedirs(self.box)
        self.name = "i7-codex-test-writer-r3"
        self.task = os.path.join(self.box, f"{self.name}.task.md")
        self.schema = os.path.join(self.box, f"{self.name}.schema.json")
        self.state_path = os.path.join(self.box, f"{self.name}.state.json")
        self.audit = os.path.join(self.box, "approvals-7.jsonl")
        with open(self.task, "w", encoding="utf-8") as f:
            f.write("新任務：照新決定以 --body-file 留言")
        with open(self.schema, "w", encoding="utf-8") as f:
            json.dump({"type": "object"}, f)
        self.new = hashlib.sha256(("新任務：照新決定以 --body-file 留言" + json.dumps({"type": "object"}, sort_keys=True))
                                  .encode()).hexdigest()[:16]
        self.screen_text, self.blocked, self.esc_clears = screen, blocked, esc_clears
        self.keys, self.prompts = [], []

    def prior(self, h):
        with open(self.state_path, "w") as f:
            json.dump({"hash": h, "phase": "submitted", "fixes": 0}, f)

    def state(self):
        with open(self.state_path) as f:
            return json.load(f)

    def screen(self, name, lines=80):
        return self.screen_text if self.blocked else "› "

    def status(self, name):
        return "blocked" if self.blocked else "working"

    def herdr(self, *a, check=True):
        if a[:2] == ("agent", "send-keys"):
            self.keys.extend(a[3:])
            if "esc" in a[3:] and self.esc_clears:
                self.blocked = False
            return {}
        if a[:2] == ("agent", "prompt"):
            if self.blocked:
                return {"error": BLOCKED}
            self.prompts.append(a[3])
            return {"result": {"agent": {"agent_status": "working"}}}
        if a[:2] == ("agent", "read"):
            return {"result": {"text": self.screen(a[2])}}
        if a[:2] == ("agent", "wait"):
            return {"result": {"agent": {"agent_status": self.status(a[2])}}}
        return {}

    def run(self, kind="codex"):
        argv = ["herdr_drive.py", "--name", self.name, "--task-file", self.task, "--schema-file", self.schema,
                "--tab", "i7", "--kind", kind, "--box", self.box, "--cwd", self.tmp, "--poll-s", "0"]
        out, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", argv), \
                mock.patch.object(hd, "ensure_agent"), \
                mock.patch.object(hd, "herdr", side_effect=self.herdr), \
                mock.patch.object(hd, "agent_status", side_effect=self.status), \
                mock.patch.object(hd, "screen", side_effect=self.screen), \
                mock.patch.object(hd, "box_in_worktree", return_value=False), \
                mock.patch.object(hd.time, "sleep"), \
                redirect_stdout(out):
            try:
                hd.main()
            except SystemExit as e:
                code = e.code
        return code, json.loads(out.getvalue().strip().splitlines()[-1])


class RejectedSubmitTest(unittest.TestCase):
    def test_prompt_rejected_as_blocked_keeps_old_state_and_reports_blocked(self):
        d = PromptDrive(TRUST)
        d.prior(OLD)
        code, data = d.run()
        self.assertEqual(code, 3, data)
        self.assertEqual(data["reason"], "trust_folder", data)
        self.assertEqual(d.state()["hash"], OLD)
        self.assertEqual(d.keys, [])
        self.assertEqual(d.prompts, [])

    def test_first_submit_rejected_as_blocked_writes_no_state(self):
        d = PromptDrive(TRUST)
        code, data = d.run()
        self.assertEqual(code, 3, data)
        self.assertFalse(os.path.exists(d.state_path))

    def test_delivered_new_task_advances_state(self):
        d = PromptDrive(TRUST, blocked=False)
        d.prior(OLD)
        code, data = d.run()
        self.assertEqual(code, 5, data)
        self.assertEqual(d.state()["hash"], d.new)
        self.assertEqual(len(d.prompts), 1)


if __name__ == "__main__":
    unittest.main()
