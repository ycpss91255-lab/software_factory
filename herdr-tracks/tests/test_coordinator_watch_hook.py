import json
import subprocess
import sys
import unittest
from pathlib import Path

import _paths  # noqa: F401


HOOKS = Path(__file__).resolve().parents[1] / "hooks"
CLI = "python3 -I .herdr-tracks/app/use/coordinator.py"
WATCH = f"{CLI} watch --all --stuck --state .box/state.json --ws ."
LOOP = f"while true; do {CLI} status --refresh --state .box/state.json; sleep 30; done"


class WatchHookTest(unittest.TestCase):
    def check_command(self, tool, command, **options):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"command": command, **options}}
        guards = [HOOKS / "gh_explicit_account.py", *HOOKS.glob("coordinator_watch.py")]
        for guard in guards:
            result = subprocess.run([sys.executable, "-I", str(guard)], input=json.dumps(event),
                                    capture_output=True, text=True, timeout=10)
            if result.returncode:
                return result.returncode
        return 0

    def test_monitor_only_accepts_product_watch_for_dispatch(self):
        codes = [self.check_command("Monitor", cmd) for cmd in
                 (WATCH, LOOP, f"{WATCH} & {LOOP}", "tail -f build.log")]
        self.assertEqual(codes, [0, 2, 2, 0])

    def test_background_bash_cannot_bypass_dispatch_watch(self):
        codes = [self.check_command("Bash", LOOP, run_in_background=True),
                 self.check_command("Bash", f"({LOOP}) &"),
                 self.check_command("Bash", "tail -f build.log", run_in_background=True)]
        self.assertEqual(codes, [2, 2, 0])
