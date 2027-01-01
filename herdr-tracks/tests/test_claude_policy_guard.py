import json
from pathlib import Path
import shlex

from init_helpers import WsCase, init


class ClaudePolicyGuardTest(WsCase):
    def setUp(self):
        super().setUp()
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        self.app = Path(self.ws).resolve() / ".herdr-tracks/app"
        self.guard = self.app / "hooks/policy_guard.py"

    def test_init_registers_bash_policy(self):
        settings = json.loads(Path(self.ws, ".claude/settings.json").read_text(encoding="utf-8"))
        scripts = [
            shlex.split(hook["command"])[2]
            for group in settings["hooks"]["PreToolUse"]
            if "Bash" in group["matcher"].split("|")
            for hook in group["hooks"] if hook["type"] == "command"
        ]
        self.assertIn(str(self.guard), scripts)
