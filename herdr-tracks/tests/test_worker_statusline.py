import io
import json
import os
import sys
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import _paths
import herdr_drive


class WorkerStatusLineTest(unittest.TestCase):
    def setUp(self):
        home = Path(_paths.tmpdir())
        self.enterContext(patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home),
                                     CLAUDE_CONFIG_DIR=str(home / ".claude")))
        self.personal = home / ".claude" / "settings.json"
        self.personal.parent.mkdir()
        self.ws = Path(_paths.tmpdir())
        workspace = self.ws / ".claude" / "settings.json"
        workspace.parent.mkdir()
        self.hooks = {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "check-shell"}]}]}
        workspace.write_text(json.dumps({"hooks": self.hooks}))

    def launch(self, raw):
        if raw is None:
            self.personal.mkdir()
        else:
            self.personal.write_bytes(raw)
        warnings = io.StringIO()
        with redirect_stderr(warnings):
            args = herdr_drive.start_args("claude", "sf-i1036-builder", worker=True, ws=str(self.ws))
        if raw is None:
            self.assertTrue(self.personal.is_dir())
        else:
            self.assertEqual(self.personal.read_bytes(), raw)
        self.assertFalse(any(arg.split("=")[0] == "--setting-sources" for arg in args))
        self.assertEqual(args.count("--settings"), 1)
        settings = json.loads(args[args.index("--settings") + 1])
        self.assertEqual(settings.get("hooks"), self.hooks)
        return settings, warnings.getvalue()

    def test_worker_overrides_only_refresh_interval(self):
        line = {"type": "command", "command": 'bash "my status.sh"', "refreshInterval": 2}
        raw = json.dumps({"statusLine": line}, indent=2).encode() + b"\n"
        settings, _ = self.launch(raw)
        self.assertEqual(settings.get("statusLine"), dict(line, refreshInterval=86400))

    def test_worker_adds_only_status_line_beside_guard_hooks(self):
        self.personal.write_text(json.dumps({
            "model": "personal-model",
            "hooks": {"Stop": [{"hooks": [{"type": "command", "command": "personal-stop"}]}]},
            "statusLine": {"type": "command", "command": "status", "refreshInterval": 5},
        }))
        args = herdr_drive.start_args("claude", "sf-i1036-builder", worker=True, ws=str(self.ws),
                                      edit_guard="guard-edit", shell_guard="guard-shell")
        self.assertEqual(json.loads(args[args.index("--settings") + 1]), {
            "promptSuggestionEnabled": False,
            "hooks": {"PreToolUse": [
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "check-shell"}]},
                {"matcher": "Write|Edit|MultiEdit|NotebookEdit",
                 "hooks": [{"type": "command", "command": "guard-edit"}]},
                {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard-shell"}]},
            ]},
            "statusLine": {"type": "command", "command": "status", "refreshInterval": 86400},
        })

    def test_worker_omits_override_and_warns_on_read_or_json_error(self):
        for raw in (b'{}', b'{"statusLine":{"type":"command","command":"status"}}',
                    b'{"statusLine":', None):
            with self.subTest(raw=raw):
                if raw is None:
                    self.personal.unlink(missing_ok=True)
                settings, warning = self.launch(raw)
                self.assertNotIn("statusLine", settings)
                if raw in (None, b'{"statusLine":'):
                    self.assertTrue(warning.strip(), "缺少設定讀取警告")
