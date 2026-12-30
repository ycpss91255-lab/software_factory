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


class PublicAudit(unittest.TestCase):
    def test_completion_publishes_only_counts(self):
        with tempfile.TemporaryDirectory() as tmp:
            runner, _, _ = test_lead_run.make(tmp)
            audit = Path(runner.audit_file)
            audit.parent.mkdir(parents=True, exist_ok=True)
            rows = []
            for role, action, category, rule in [
                ("tester", "approved", "auto", "local"),
                ("tester", "approved", "auto", "local"),
                ("tester", "escalate", "major", "system"),
                ("builder", "rejected", "contract", "history_rewrite"),
            ]:
                rows.append({"role": role, "action": action, "class": category, "rule": rule,
                             "type": "command", "ts": "2026-01-02T03:04:05Z",
                             "target": f"bash .box/custom/run_{action}.sh 7"})
            raw = "".join(json.dumps(row) + "\n" for row in rows)
            audit.write_text(raw, encoding="utf-8")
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
            self.assertEqual(audit.read_text(encoding="utf-8"), raw)
            self.assertEqual(len(sent), 1)
            body = sent[0]
            self.assertIn("共 4 次：批准 2、拒絕 1、上報 1", body)
            for fragment in ("run_approved.sh", "run_rejected.sh", "run_escalate.sh",
                             ".box/custom", "2026-01-02T03:04:05Z"):
                with self.subTest(fragment=fragment):
                    self.assertNotIn(fragment, body)
            for counts in ("tester：批准 2、拒絕 0、上報 1", "builder：批准 0、拒絕 1、上報 0",
                           "自動放行／local 2", "拒絕／history_rewrite 1", "上報／system 1"):
                with self.subTest(counts=counts):
                    self.assertIn(counts, body)
