import io
import json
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
            "--max-fixes", str(max_fixes)]
    sent = []

    def visible(*args):
        return SCREEN if visible_from_start or sent else ""

    def herdr(*args, **kwargs):
        if args[:2] == ("agent", "prompt"):
            sent.append(args)
        if args[:2] == ("agent", "wait"):
            return {"result": {"agent": {"agent_status": "done"}}}
        return {"raw": visible()}

    output, code = io.StringIO(), None
    with mock.patch.object(sys, "argv", argv), mock.patch.object(drive, "ensure_agent"), \
            mock.patch.object(drive, "herdr", side_effect=herdr), \
            mock.patch.object(drive, "screen", side_effect=visible), \
            mock.patch.object(drive, "agent_status", return_value="done"), \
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
