import json
import subprocess
import sys
import unittest
from pathlib import Path


HOOK = Path(__file__).resolve().parents[1] / "hooks" / "coordinator_watch.py"


class WatchPollingTest(unittest.TestCase):
    def test_allows_loop_running_lead(self):
        self.check_tools("for issue in 731 732; do python3 -I .herdr-tracks/app/use/lead_run.py --config sf.toml --issue $issue; done", 0)

    def test_allows_lead_run(self):
        self.check_tools("python3 -I .herdr-tracks/app/use/lead_run.py --config sf.toml --issue 731", 0)

    def test_rejects_polling_after_physical_cd(self):
        self.check_tools("cd -P .box && while true; do cat state.json; sleep 30; done", 2)

    def test_rejects_issue_comment_polling(self):
        self.check_tools("while true; do gh issue view 731 -c; sleep 30; done", 2)

    def check_tools(self, command, expected):
        for tool, options in (("Monitor", {}), ("Bash", {"run_in_background": True})):
            with self.subTest(tool=tool):
                event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                         "tool_input": {"command": command, **options}}
                result = subprocess.run([sys.executable, "-I", str(HOOK)], input=json.dumps(event),
                                        capture_output=True, text=True, timeout=10)
                self.assertEqual(result.returncode, expected, result.stderr)
