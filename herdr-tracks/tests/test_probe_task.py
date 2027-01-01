import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest

import _paths
import lead_run
import test_lead_run as fixture


ROOT = Path(__file__).resolve().parents[1]


class ProbeTask(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.runner, _, _ = fixture.make(str(Path(folder.name).resolve()))
        self.runner.ctx.update(round=1, head="a" * 40, pr=12)
        self.task = self.runner.review_task("tester", 12)

    def test_task_asks_for_probe_runs(self):
        check = lead_run.FIND_SCHEMA["properties"]["checks"]["items"]
        self.assertIn("probes", check["properties"])
        self.assertNotIn("probes", check["required"])
        self.assertIn("probes", self.task)
        self.assertNotIn("checks 填空陣列", self.task)

    def test_task_command_passes_tester_policy(self):
        found = re.search(r"python3 -I \S*tools/probe\.py[^\n；，。（`<]*", self.task)
        self.assertIsNotNone(found, "任務沒有反例指令")
        r = self.runner
        command = found[0].strip().replace(str(ROOT), f"{r.ws}/.herdr-tracks/app") + " <<'PY'\nprint(1)\nPY"
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE="tester", HERDR_TRACKS_WS=r.ws,
                   HERDR_TRACKS_WORKTREE=r.wt_path, HERDR_TRACKS_BOX=r.box)
        data = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=r.wt_path, tool_input={"command": command})
        result = subprocess.run([sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                                env=env, input=json.dumps(data), capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, command + "\n" + result.stderr)
