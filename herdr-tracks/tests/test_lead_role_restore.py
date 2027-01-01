import json
import os
from pathlib import Path
from unittest.mock import patch

from test_lead_role_audit import LogCase
import roles


class RestoreTest(LogCase):
    def test_restore_first_auto_switch_before_next_dispatch(self):
        settings = self.root / "settings/role_switch.json"
        policy = json.loads(settings.read_text())
        del policy["value"]["priority"]["code_review"]
        settings.write_text(json.dumps(policy))
        flags = ["--no-behavior", "--box", str(self.root.parent / ".box")]
        self.screen.script.append(KeyboardInterrupt)
        with self.assertRaises(KeyboardInterrupt):
            self.cli(self.tmp, flags)
        self.assertEqual(self.calls[0], ("builder", "agy"))
        log = self.root / "role-switch.jsonl"
        self.assertEqual(len(log.read_text().splitlines()), 1)
        self.update(None)
        args = ["restore", "--ws", str(self.root.parent), "--config", str(Path(self.tmp, "c.toml")),
                "--reason", "回復原選派", "--quota", json.dumps(dict(codex=95, agy=70, claude=80))]
        with patch.dict(os.environ, HERDR_TRACKS_ROLE="coordinator"):
            os.environ.pop("HERDR_TRACKS_ISSUE", None)
            self.assertEqual(roles.main(args), 0)
        row = self.rows("coding")[-1]
        self.assertEqual((row["issue"], row["old"], row["new"]), (7, "agy", "codex"))
        self.calls.clear()
        self.cli(self.tmp, flags)
        self.assertEqual(self.calls[0], ("builder", "codex"))
