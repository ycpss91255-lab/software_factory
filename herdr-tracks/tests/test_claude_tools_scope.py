import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as drive

SLIM_FLAGS = ("--tools", "--strict-mcp-config", "--disable-slash-commands")


class ClaudeToolsScopeTest(unittest.TestCase):
    def test_known_worker_only_gains_tool_limits(self):
        ws = Path(_paths.tmpdir())
        (ws / ".claude").mkdir()
        (ws / ".claude/settings.json").write_text('{"hooks": {}}')
        for role in ("builder", "test-writer", "tester", "review-spec", "review-standards", "review-final"):
            name = f"sf-i853-{role}-r2"
            for machine in (None, "remote"):
                with self.subTest(name=name, machine=machine), mock.patch.object(drive, "MACHINE", machine), \
                        redirect_stderr(io.StringIO()) as stderr:
                    args = drive.start_args("claude", name, "opus", "high", ["/outside"], worker=True, ws=str(ws),
                                            shell_guard="guard-shell", settings_file="remote.json")
                    self.assertEqual(stderr.getvalue(), "")
                    for flag in SLIM_FLAGS:
                        self.assertEqual(args.count(flag), 1, flag)
                    at = args.index("--tools")
                    rest = [x for x in args[:at] + args[at + 2:] if x not in SLIM_FLAGS]
                    settings = rest.pop(rest.index("--settings") + 1)
                    if machine:
                        self.assertEqual(settings, "remote.json")
                    else:
                        self.assertEqual(json.loads(settings)["hooks"], {"PreToolUse": [
                            {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard-shell"}]}]})
                    self.assertEqual(rest, ["--permission-mode", "auto", "--disallowedTools", "SendMessage", "-n", name,
                                            *([] if machine else ["--add-dir", str(ws)]), "--settings",
                                            "--model", "opus", "--effort", "high", "--add-dir", "/outside"])
