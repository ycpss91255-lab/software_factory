import json
import subprocess
import sys
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "coordinator_watch.py"
LOOPS = (
    "while true; do cat /dev/null; sleep 30; done",
    "until false; do ls; sleep 30; done",
    "for i in 1 2 3; do date; sleep 30; done",
    "watch -n 30 date",
)


class WatchLoopsTest(unittest.TestCase):
    def test_rejects_any_polling_loop_regardless_of_target(self):
        for command in LOOPS:
            for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.run_hook(tool, command, options), 2)

    def test_allows_non_loop_background_commands(self):
        for command in ("tail -f build.log", "sleep 30 && date"):
            for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.run_hook(tool, command, options), 0)

    def test_timeout_restricts_only_watch_commands(self):
        for prefix in ("timeout 60", "timeout --foreground 1m",
                       "timeout -k 5s 90s", "timeout --signal=TERM 2m"):
            for action, expected in (("watch -n 5 date", 2), ("echo watch", 0)):
                command = f"{prefix} {action}"
                for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                    with self.subTest(command=command, tool=tool):
                        self.assertEqual(self.run_hook(tool, command, options), expected)

    def test_rejects_polling_in_wrapped_shells(self):
        loop = "while true; do gh issue view 731 -c; sleep 30; done"
        for prefix in ("bash -e -c", "bash -ec", "sh -e -c", "sh -ec", "nice bash -c"):
            command = f"{prefix} '{loop}'"
            for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
                with self.subTest(command=command, tool=tool):
                    self.assertEqual(self.run_hook(tool, command, options), 2)

    def run_hook(self, tool, command, options):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": {"command": command, **options}}
        result = subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(event),
                                capture_output=True, text=True, timeout=10)
        return result.returncode


if __name__ == "__main__":
    unittest.main()
