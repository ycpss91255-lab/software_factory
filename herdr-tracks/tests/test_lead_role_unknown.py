import json

from test_lead_auto_roles import AutoCase


class UnknownTest(AutoCase):
    def test_unknown_keeps_current_with_audit(self):
        self.update(None)
        self.completed(self.tmp)
        self.assertEqual(self.calls[0], ("builder", "codex"))
        log = self.root / "role-switch.jsonl"
        self.assertTrue(log.is_file(), "讀不到額度時沒有角色紀錄")
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        self.assertTrue(any(row["role"] == "coding" and row["old"] == row["new"] == "codex"
                            and row["quota"]["codex"] is None and row["reason"] for row in rows))
