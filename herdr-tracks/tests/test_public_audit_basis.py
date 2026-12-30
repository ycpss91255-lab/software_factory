import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import _paths  # noqa: F401
import lead
import lead_io
import test_lead
import test_lead_run


class PublicAuditBasis(unittest.TestCase):
    def publish(self, rows):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        runner, _, _ = test_lead_run.make(tmp.name)
        audit = Path(runner.audit_file)
        audit.parent.mkdir(parents=True, exist_ok=True)
        audit.write_text("".join(json.dumps(row, ensure_ascii=False) + "\n" for row in rows), encoding="utf-8")
        sent = []

        def gh(cmd, env, stdin=None):
            if cmd[1:3] == ["issue", "comment"]:
                sent.append(stdin)
                return 0, "https://github.com/o/r/issues/7#issuecomment-1"
            return 0, "lead"

        delivery = runner.bind(lead_io.LeadIO("o/r", "lead", run=gh))
        flow = test_lead.FakeIO([test_lead.OK])
        flow.audit_section = delivery.audit_section
        flow.comment = delivery.comment
        lead.run_issue(7, flow)
        self.assertEqual(len(sent), 1)
        self.assertNotIn(str(audit), sent[0])
        self.assertNotIn(audit.name, sent[0])
        return sent[0]

    def test_role_counts_include_policy_decisions(self):
        body = self.publish([
            {"ts": "2026-01-02T03:04:05Z", "role": "reviewer", "type": "command", "action": action,
             "verdict": verdict, "class": category, "rule": rule, "target": "", "basis": ""}
            for action, verdict, category, rule in [
                ("approved", "allow", "policy", "policy"),
                ("approved", "allow", "policy", "policy"),
                ("approved", "auto", "auto", "local"),
                ("rejected", "deny", "policy", "policy"),
            ]
        ])
        self.assertIn("共 4 次：批准 3、拒絕 1、上報 0", body)
        self.assertIn("reviewer：批准 3、拒絕 1、上報 0", body)

    def test_basis_hides_command_content(self):
        body = self.publish([
            {"ts": "2026-01-02T03:04:05Z", "role": "builder", "type": "edit", "action": "rejected",
             "verdict": "deny", "class": "contract", "rule": "outside_workspace", "target": "",
             "basis": "寫入 ../tools/deny_labhost7.sh 不在本 issue 的 worktree 或 <box>（#346）"},
            {"ts": "2026-01-02T03:04:06Z", "role": "builder", "type": "command", "action": "escalate",
             "verdict": "uncovered", "class": "major", "rule": "unverifiable", "target": "",
             "basis": "無法判定 bash ../tools/ask_labhost8.sh 7"},
        ])
        self.assertIn("共 2 次：批准 0、拒絕 1、上報 1", body)
        for fragment in ("deny_labhost7", "ask_labhost8", "../tools"):
            with self.subTest(fragment=fragment):
                self.assertNotIn(fragment, body)
