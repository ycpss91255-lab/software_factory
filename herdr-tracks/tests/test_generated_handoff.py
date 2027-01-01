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


class PublishedInbox(Inbox):
    def worker_record(self, issue, pr, body, head, **kwargs):
        super().worker_record(issue, pr, body, head, **kwargs)
        if pr:
            comment = dict(author=kwargs["author"], body=body)
            self.snap = dict(self.snap, comments=[*self.snap["comments"], comment])


class GeneratedHandoff(unittest.TestCase):
    def run_fields(self, change=None):
        io, drive = PublishedInbox(), chain_drive()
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

    def test_reject_embedded_json(self):
        for value in ("核對[1,2]", "核對{}"):
            with self.subTest(value=value):
                io, attempts, code = self.run_fields(lambda result: result.update(conclusion=value))
                self.assertEqual(len(attempts), 2)
                self.assertIn("conclusion", attempts[-1])
                self.assertEqual(code, 0)
                self.assertEqual(len(io.sent), len(ROLES))
                self.assertFalse(any(value in body for body in io.sent))
                self.assertTrue(any("核對完成（review-spec）" in body for body in io.sent))

    def test_reject_model_next_to_chinese(self):
        for value in ("使用Codex核對", "使用Codex", "Codex核對"):
            with self.subTest(value=value):
                io, attempts, code = self.run_fields(lambda result: result.update(conclusion=value))
                self.assertEqual(len(attempts), 2)
                self.assertIn("conclusion", attempts[-1])
                self.assertEqual(code, 0)
                self.assertEqual(len(io.sent), len(ROLES))
                self.assertFalse(any(value in body for body in io.sent))
                self.assertTrue(any("核對完成（review-spec）" in body for body in io.sent))

    def test_only_corrected_fields_publish_with_one_failure_budget(self):
        for label, field, value in (
            ("模型", "conclusion", "使用 Codex 核對"),
            ("個資", "conclusion", "聯絡 person" + "@example.org"),
            ("無依據", "notes", ["已核對"]),
            ("圍欄", "conclusion", "核對\n```python\npass\n```"),
            ("物件", "conclusion", '{"role":"builder"}'),
            ("附加區塊", "conclusion", '核對\n```json\n{"phase":"build"}\n```'),
            ("超長", "conclusion", "長" * 70000),
            ("缺欄", "conclusion", None),
        ):
            with self.subTest(label=label):
                def change(result):
                    if value is None:
                        result.pop(field)
                    else:
                        result[field] = value

                io, attempts, code = self.run_fields(change)
                self.assertEqual(len(attempts), 2)
                self.assertIn(field, attempts[-1])
                self.assertEqual(code, 0)
                self.assertEqual(len(io.sent), len(ROLES))
                corrected = [body for body in io.sent if "核對完成（review-spec）" in body]
                self.assertEqual(len(corrected), 1)
                self.assertIn(SOURCE, corrected[0])
                self.assertFalse(pr_gates.draft_handoff_errors(corrected[0], True))
