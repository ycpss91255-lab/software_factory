import io
import json
import os
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from unittest.mock import patch

from test_init_role_chain import Base
import roles


class SwitchCase(Base):
    def setUp(self):
        super().setUp()
        self.cfg = self.config('[roles]\ncoding="codex"\ncode_review="codex"\n')
        self.setting("role_code_review", "codex")
        self.priority = dict(coding=["codex", "agy"], test_writers=["codex", "claude"],
                             acceptance=["claude", "codex"], code_review=["codex", "claude"],
                             final_review=["claude", "codex", "agy"])
        self.setting("role_switch", dict(priority=self.priority, reserve=dict(codex=10, agy=15, claude=5)))
        self.root = Path(self.ws, ".herdr-tracks")
        self.quota = dict(codex=8, agy=70, claude=60)

    def invoke(self, changes=None, actor="coordinator"):
        args = ["switch" if changes else "restore", "--ws", self.ws, "--config", self.cfg_path,
                "--reason", "週額度不足", "--quota", json.dumps(self.quota)]
        if changes:
            args.extend(["--changes", json.dumps(changes)])
        out = io.StringIO()
        with patch.dict(os.environ, HERDR_TRACKS_ROLE=actor), redirect_stdout(out):
            rc = roles.main(args)
        return rc, out.getvalue()

    def current(self):
        import tomllib
        resolved = roles.resolve_all(tomllib.loads(Path(self.cfg_path).read_text()), self.ws)
        return dict(resolved["chain"], coding=resolved["roles"]["coding"])


class SwitchTest(SwitchCase):
    def test_audited_batch_and_restore(self):
        before = self.current()
        changes = dict(coding="agy", test_writers=["claude"], acceptance="codex",
                       code_review="claude", final_review="codex")
        self.quota["codex"] = 45
        rc, out = self.invoke(changes)
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.current(), changes)
        log = self.root / "role-switch.jsonl"
        rows = [json.loads(line) for line in log.read_text().splitlines()]
        for role, new in changes.items():
            row = next(r for r in rows if r["role"] == role)
            datetime.fromisoformat(row["time"])
            self.assertEqual((row["old"], row["new"], row["reason"], row["quota"]),
                             (before[role], new, "週額度不足", self.quota))
        rc, out = self.invoke()
        self.assertEqual(rc, 0, out)
        self.assertEqual(self.current(), before)
        self.assertGreater(len(log.read_text().splitlines()), len(rows))
