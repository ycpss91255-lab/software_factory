import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tomllib

from init_helpers import WsCase, codex_hook_records, init, install_harness, snapshot
import use_check


class Terminal(io.StringIO):
    def isatty(self):
        return True


class HookTrustTest(WsCase):
    def setUp(self):
        super().setUp()
        self.config = Path(self.home, ".codex/config.toml")
        self.hooks = Path(self.ws, ".codex/hooks.json")

    def interact(self, answer="y", only=("trust",)):
        output = Terminal()
        init.interact_all(self.ws, Terminal(answer + "\n"), output, home=self.home, only=only, env={})
        return output.getvalue()

    def test_only_terminal_consent_can_write_trust(self):
        install_harness(self.ws)
        before = snapshot(self.home)
        self.interact("n")
        self.assertEqual(snapshot(self.home), before)
        env = dict(os.environ, HOME=self.home, CODEX_HOME=str(self.config.parent))
        env.pop("HERDR_TRACKS_AGENT", None)
        result = subprocess.run(
            [sys.executable, "-I", init.__file__, "--ws", self.ws, "--home", self.home,
             "--only", "trust", "--apply", "--yes"],
            env=env, input="y\n", capture_output=True, text=True, timeout=20,
        )
        self.assertIn("trust", result.stdout.lower(), result.stderr)
        self.assertEqual(snapshot(self.home), before, "piped consent changed HOME")
