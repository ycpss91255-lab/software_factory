import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as drive
from test_agy_prompt import COMMAND, PROMPT

SCREEN = PROMPT.format(command=COMMAND)


def run_drive(visible_from_start, max_fixes):
    root = Path(_paths.tmpdir())
    task, schema = root / "task.md", root / "schema.json"
    task.write_text("test")
    schema.write_text('{"type":"object"}')
    argv = ["drive", "--kind", "agy", "--name", "builder", "--use-pane", "p9",
            "--task-file", str(task), "--schema-file", str(schema), "--box", str(root / "box"),
            "--max-fixes", str(max_fixes), "--gh-user", "test"]
    sent = []
    started = False
    real_run = subprocess.run

    def run_command(args, **kwargs):
        nonlocal started
        if args[0] != "herdr":
            return real_run(args, **kwargs)
        command = args[1:3]
        out = "{}"
        if command == ["agent", "start"]:
            started = True
        elif command == ["agent", "prompt"]:
            sent.append(args)
        elif command == ["agent", "read"]:
            out = SCREEN if visible_from_start or sent else ""
        elif command in (["agent", "get"], ["agent", "wait"]):
            if not started:
                return subprocess.CompletedProcess(args, 1, "", "agent not found")
            out = json.dumps({"result": {"agent": {"agent_status": "done", "pane_id": "p9"}}})
        return subprocess.CompletedProcess(args, 0, out, "")

    output, code = io.StringIO(), None
    with mock.patch.object(sys, "argv", argv), \
            mock.patch.object(subprocess, "run", side_effect=run_command), \
            mock.patch.object(drive.time, "sleep"), redirect_stdout(output):
        try:
            drive.main()
        except SystemExit as end:
            code = end.code
    return code, json.loads(output.getvalue()), len(sent)


class AgyDoneLimitTest(unittest.TestCase):
    def test_prompt_is_reported_when_no_retries_remain(self):
        code, result, sent = run_drive(visible_from_start=False, max_fixes=0)
        self.assertEqual((code, result["status"], result.get("reason")), (3, "blocked", "approval_prompt"))
        self.assertEqual(sent, 1)
        self.assertIn(COMMAND, result["screen"])


if __name__ == "__main__":
    unittest.main()
