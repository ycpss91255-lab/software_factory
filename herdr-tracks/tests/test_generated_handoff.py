import hashlib
import json
import unittest
from pathlib import Path

import _paths
import handoff
import lead
import lead_run
import pr_gates
from test_lead_handoff_precheck import Inbox
from test_lead_run import make, ok
from test_red_by_tester_chain import chain_drive, val
from test_two_stage_review import FINAL_PASS, TWO


ROLES = {
    "test-writer": ("test", "tester", None),
    "builder": ("build", "builder", 12),
    "tester": ("test", "tester", 12),
    "review-spec": ("review", "reviewer", 12),
    "review-standards": ("review", "reviewer", 12),
    "review-final": ("review", "reviewer", 12),
}
SOURCE = "https://example.org/issues/7"


class GeneratedHandoff(unittest.TestCase):
    def run_fields(self, change=None):
        io, drive = Inbox(), chain_drive()
        drive.on("review-final", ok(FINAL_PASS))
        attempts = []

        def dispatch(argv):
            rc, raw = drive(argv)
            data = json.loads(raw)
            name = val(argv, "--name")
            slot = next(key for key in ROLES if key in name)
            task = drive.tasks[name][-1]
            result = data["result"]
            result.update(conclusion=f"核對完成（{slot}）", notes=[SOURCE])
            if slot == "review-spec":
                attempts.append(task)
                if change and len(attempts) == 1:
                    change(result)
            schema = json.loads(Path(val(argv, "--schema-file")).read_text())
            digest = hashlib.sha256((task + json.dumps(schema, sort_keys=True)).encode()).hexdigest()[:16]
            path = Path(val(argv, "--box")) / f"{name}.{digest}.result.json"
            path.write_text(json.dumps(result), encoding="utf-8")
            return rc, json.dumps(data)

        resolved = dict(TWO, chain=dict(TWO["chain"], test_writers=TWO["chain"]["test_writers"][:1]))
        runner, _, _ = make(_paths.tmpdir(), drive=dispatch, io=io, resolved=resolved,
                            patch_id_fn=lambda: io.head)
        runner.bind(io)
        outcome = lead.run_issue(7, io, max_failures=1)
        return io, attempts, lead_run.exit_code(outcome["status"])

    def test_result_fields_generate_checked_handoffs(self):
        io, _, code = self.run_fields()
        self.assertEqual(len(io.sent), len(ROLES))
        self.assertEqual(code, 0)
        for slot, expected in ROLES.items():
            with self.subTest(slot=slot):
                matches = [body for body in io.sent if f"核對完成（{slot}）" in body]
                self.assertEqual(len(matches), 1)
                body = matches[0]
                self.assertIn(SOURCE, body)
                self.assertFalse(pr_gates.draft_handoff_errors(body, True))
                block = handoff.parse(body)
                self.assertEqual((block["phase"], block["role"], block["pr"]), expected)
                self.assertEqual(block["issue"], 7)
                self.assertRegex(block["task_hash"], r"^[0-9a-f]{16}$")
                if slot.startswith("review-") or slot == "tester":
                    self.assertEqual(block["head_sha"], io.head)
