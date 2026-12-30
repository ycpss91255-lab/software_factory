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
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402

TRUST = "Quick safety check: Is this a project you created or one you trust?\n  1. Yes, I trust this folder\n  2. No, exit"
OLD = "0123456789abcdef"
BLOCKED = json.dumps({"error": {"code": "agent_blocked", "message": "agent is blocked"}, "id": "cli:agent:prompt"})


class PromptDrive:
    def __init__(self, screen, blocked=True, esc_clears=True, kind="codex"):
        self.tmp = _paths.tmpdir()
        self.box = os.path.join(self.tmp, "box")
        os.makedirs(self.box)
        self.name = f"i7-{kind}-test-writer-r3"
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
        if a[:2] in (("agent", "send-keys"), ("pane", "send-keys")):
            self.keys.extend(a[3:])
            if "esc" in a[3:] and self.esc_clears:
                self.blocked = False
            return {}
        if a[:2] == ("agent", "list"):
            return {"result": {"agents": [{"name": self.name, "pane_id": "pW"}]}}
        if a[:2] == ("pane", "read"):
            return {"result": {"text": self.screen(self.name)}}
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

    def audit_entries(self):
        if not os.path.exists(self.audit):
            return []
        with open(self.audit, encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def run(self, kind="codex", audit_role=None):
        argv = ["herdr_drive.py", "--name", self.name, "--task-file", self.task, "--schema-file", self.schema,
                "--tab", "i7", "--kind", kind, "--box", self.box, "--cwd", self.tmp, "--poll-s", "0", "--role", "tester"]
        if audit_role:
            argv += ["--audit-role", audit_role]
        out, code = io.StringIO(), None
        with mock.patch.object(sys, "argv", argv), mock.patch.object(sys, "stderr", io.StringIO()), \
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
        lines = out.getvalue().strip().splitlines()
        return code, json.loads(lines[-1]) if lines else {}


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


class SupersededPromptTest(unittest.TestCase):
    def test_new_task_rejects_old_prompt_with_esc_then_submits(self):
        d = PromptDrive(GH_H10)
        d.prior(OLD)
        code, data = d.run("codex")
        self.assertEqual(code, 5, data)
        self.assertEqual(d.keys, ["esc"])
        self.assertEqual(len(d.prompts), 1)
        self.assertIn(d.task, d.prompts[0])
        self.assertEqual(d.state()["hash"], d.new)

    def test_claude_leaves_superseded_codex_prompt_untouched(self):
        d = PromptDrive(GH_H10, kind="claude")
        d.prior(OLD)
        code, data = d.run("claude")
        self.assertEqual(d.keys, [])
        self.assertEqual(code, 3, data)
        self.assertEqual(d.prompts, [])
        self.assertEqual(d.state()["hash"], OLD)

    def test_rejection_is_audited(self):
        d = PromptDrive(GH_H10)
        d.prior(OLD)
        code, _ = d.run(audit_role="test_writer")
        entries = d.audit_entries()
        self.assertEqual(len(entries), 1, (code, entries))
        e = entries[0]
        self.assertEqual((e["action"], e["verdict"], e["rule"], e["type"]), ("rejected", "deny", "superseded", "command"))
        self.assertEqual(e["role"], "test_writer")
        for k in ("ts", "class", "basis"):
            self.assertTrue(e.get(k), k)
        self.assertIn("target", e)
        self.assertNotIn("/ho" + "me/", json.dumps(e, ensure_ascii=False))

    def test_still_blocked_after_esc_keeps_old_state(self):
        d = PromptDrive(GH_H10, esc_clears=False)
        d.prior(OLD)
        code, data = d.run()
        self.assertEqual(code, 3, data)
        self.assertEqual(d.keys, ["esc"])
        self.assertEqual(d.prompts, [])
        self.assertEqual(d.state()["hash"], OLD)

    def test_same_task_blocked_at_prompt_sends_no_key(self):
        d = PromptDrive(GH_H10)
        d.prior(d.new)
        code, data = d.run()
        self.assertEqual(code, 3, data)
        self.assertEqual(data["reason"], "approval_prompt")
        self.assertEqual(d.keys, [])
        self.assertEqual(d.audit_entries(), [])

    def test_first_task_blocked_at_prompt_sends_no_key(self):
        d = PromptDrive(GH_H10)
        code, _ = d.run()
        self.assertEqual(code, 3)
        self.assertEqual(d.keys, [])

    def test_non_approval_screen_sends_no_key(self):
        d = PromptDrive(TRUST)
        d.prior(OLD)
        d.run()
        self.assertEqual(d.keys, [])
        self.assertEqual(d.audit_entries(), [])

    def test_never_sends_an_approve_key(self):
        for screen, clears in ((GH_H10, True), (GH_H10, False), (TRUST, True)):
            for kind in ("codex", "claude"):
                d = PromptDrive(screen, esc_clears=clears)
                d.prior(OLD)
                d.run(kind)
                self.assertTrue(set(d.keys) <= {"esc"}, (kind, d.keys))


class AuditPathTest(unittest.TestCase):
    def test_drive_audit_path_matches_lead_run_audit_file(self):
        r, d, _ = make(_paths.tmpdir(), drive=chain_drive(), resolved=CHAIN)
        r.verify(7)
        self.assertTrue(d.calls)
        for argv in d.calls:
            issue = hd.issue_from_tab(val(argv, "--tab"))
            self.assertEqual(os.path.join(val(argv, "--box"), f"approvals-{issue}.jsonl"), r.audit_file)

    def test_drive_audit_role_matches_approve_cmd_role(self):
        r, d, _ = make(_paths.tmpdir(), drive=chain_drive(), resolved=CHAIN)
        r.verify(7)
        seen = {}
        for argv in d.calls:
            name = val(argv, "--name")
            seen[name] = val(argv, "--audit-role")
            if "test-writer" in name:
                want = "test_writer"
            elif "builder" in name:
                want = "builder"
            else:
                want = "tester" if name.endswith("-tester") else "reviewer"
            self.assertEqual(seen[name], want, name)
        self.assertIn("test_writer", seen.values())
        self.assertIn("builder", seen.values())


if __name__ == "__main__":
    unittest.main()
