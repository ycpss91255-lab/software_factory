import json
import os
from datetime import datetime
from unittest.mock import patch

from test_lead_auto_roles import AutoCase


class LogCase(AutoCase):
    def rows(self, role):
        log = self.root / "role-switch.jsonl"
        self.assertTrue(log.is_file(), "自動選派沒有角色紀錄")
        return [row for row in map(json.loads, log.read_text().splitlines()) if row["role"] == role]


class AuditTest(LogCase):
    def test_lead_switch_records_reason_and_quota(self):
        env = patch.dict(os.environ, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ISSUE="7")
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("HERDR_TRACKS_ROLE", None)
        self.completed(self.tmp)
        rows = self.rows("coding")
        self.assertEqual([(row["old"], row["new"]) for row in rows], [("codex", "agy")])
        datetime.fromisoformat(rows[0]["time"])
        self.assertTrue(rows[0]["reason"])
        self.assertEqual(rows[0]["quota"], dict(codex=9, agy=70, claude=80))
