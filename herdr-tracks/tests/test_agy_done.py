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


class AgyDoneTest(unittest.TestCase):
    def test_done_at_permission_prompt_blocks_without_retry(self):
        root = Path(_paths.tmpdir())
        task, schema = root / "task.md", root / "schema.json"
        task.write_text("test")
        schema.write_text('{"type":"object"}')
        argv = ["drive", "--kind", "agy", "--name", "builder", "--use-pane", "p9",
                "--task-file", str(task), "--schema-file", str(schema), "--box", str(root / "box"),
                "--max-fixes", "1"]
        sent = []
        prompt = PROMPT.format(command=COMMAND)

        def visible(*args):
            return prompt if sent else ""

        def herdr(*args, **kwargs):
            if args[:2] == ("agent", "prompt"):
                sent.append(args)
            if args[:2] == ("agent", "wait"):
                return {"result": {"agent": {"agent_status": "done"}}}
            return {"raw": visible()}

        output = io.StringIO()
        with mock.patch.object(sys, "argv", argv), mock.patch.object(drive, "ensure_agent"), \
                mock.patch.object(drive, "herdr", side_effect=herdr), \
                mock.patch.object(drive, "screen", side_effect=visible), \
                mock.patch.object(drive, "agent_status", return_value="done"), \
                mock.patch.object(drive.time, "sleep"), redirect_stdout(output), \
                self.assertRaises(SystemExit) as end:
            drive.main()
        self.assertEqual(len(sent), 1)
        self.assertEqual(end.exception.code, 3)
        result = json.loads(output.getvalue())
        self.assertEqual((result["status"], result["reason"]), ("blocked", "approval_prompt"))
        self.assertIn(COMMAND, result["screen"])
