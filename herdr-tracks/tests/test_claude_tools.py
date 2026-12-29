import io
import json
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

import _paths
import herdr_drive as drive


class ClaudeToolsTest(unittest.TestCase):
    def test_worker_tools(self):
        ws = Path(_paths.tmpdir())
        (ws / ".claude").mkdir()
        workspace = {"matcher": "Bash", "hooks": [{"type": "command", "command": "policy"}]}
        (ws / ".claude/settings.json").write_text(json.dumps({
            "hooks": {"PreToolUse": [workspace]}
        }))
        expected = {"promptSuggestionEnabled": False, "hooks": {"PreToolUse": [
            workspace,
            {"matcher": "Write|Edit|MultiEdit|NotebookEdit",
             "hooks": [{"type": "command", "command": "guard-edit"}]},
            {"matcher": "Bash", "hooks": [{"type": "command", "command": "guard-shell"}]},
        ]}}
        for role in ("builder", "test-writer", "tester", "review-spec", "review-standards", "review-final"):
            for name in (f"sf-i853-{role}", f"i853-claude-{role}-r2", f"sf-i853-{role}-r10"):
                for machine in (None, "remote"):
                    with self.subTest(name=name, machine=machine), mock.patch.object(drive, "MACHINE", machine):
                        args = drive.start_args("claude", name, worker=True, ws=str(ws),
                                                edit_guard="guard-edit", shell_guard="guard-shell",
                                                settings_file="remote.json")
                        self.assertEqual(args[args.index("--permission-mode") + 1], "auto")
                        self.assertEqual(args[args.index("--disallowedTools") + 1], "SendMessage")
                        self.assertEqual(args.count("--settings"), 1)
                        settings = args[args.index("--settings") + 1]
                        if machine:
                            self.assertEqual(settings, "remote.json")
                        else:
                            self.assertEqual(json.loads(settings), expected)
                        self.assertEqual(args.count("--tools"), 1)
                        self.assertCountEqual(args[args.index("--tools") + 1].split(","),
                                              ["Bash", "Read", "Write", "Edit"])
                        self.assertIn("--strict-mcp-config", args)
                        self.assertIn("--disable-slash-commands", args)

    def test_lead_keeps_full_tools(self):
        for name in ("sf-i853-lead", "i853-claude-lead"):
            args = drive.start_args("claude", name)
            for flag in ("--tools", "--strict-mcp-config", "--disable-slash-commands", "--disallowedTools"):
                self.assertNotIn(flag, args)

    def test_unknown_worker_warns_and_keeps_full_tools(self):
        for name in ("sf-i853-builder-extra-r2", "i853-claude-unknown",
                     "sf-i853-unknown-test-writer", "i853-claude-unknown-test-writer-r2"):
            with self.subTest(name=name), redirect_stderr(io.StringIO()) as stderr:
                args = drive.start_args("claude", name, worker=True)
                self.assertEqual(args[args.index("--disallowedTools") + 1], "SendMessage")
                for flag in ("--tools", "--strict-mcp-config", "--disable-slash-commands"):
                    self.assertNotIn(flag, args)
                self.assertTrue(stderr.getvalue().strip(), "未知角色未顯示警告")
