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
        self.enterContext(patch.dict(os.environ, HOME=str(home), USERPROFILE=str(home)))
        self.personal = home / ".claude" / "settings.json"
        self.personal.parent.mkdir()
        self.ws = Path(_paths.tmpdir())
        workspace = self.ws / ".claude" / "settings.json"
        workspace.parent.mkdir()
        self.hooks = {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "check-shell"}]}]}
        workspace.write_text(json.dumps({"hooks": self.hooks}))

    def launch(self, raw):
        self.personal.write_bytes(raw)
        warnings = io.StringIO()
        with redirect_stderr(warnings):
            args = herdr_drive.start_args("claude", "n", worker=True, ws=str(self.ws))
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
