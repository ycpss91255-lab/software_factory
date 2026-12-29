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

    def test_warning_only_for_unknown_claude_worker(self):
        for kind, name, worker in (("claude", "sf-i853-lead", False), ("claude", "i853-claude-lead", False),
                                   ("codex", "sf-i853-builder", True), ("codex", "sf-i853-unknown", True),
                                   ("agy", "sf-i853-tester", True), ("agy", "sf-i853-unknown", True)):
            with self.subTest(kind=kind, name=name), redirect_stderr(io.StringIO()) as stderr:
                args = drive.start_args(kind, name, worker=worker)
                self.assertEqual(stderr.getvalue(), "")
                self.assertFalse(set(SLIM_FLAGS) & set(args))
        with self.subTest(name="research"), redirect_stderr(io.StringIO()):
            args = drive.start_args("claude", "sf-i853-research", worker=True)
            self.assertFalse(set(SLIM_FLAGS) & set(args))
        for name in ("sf-i853-unknown-r2", "sf-i853-unknown-test-writer", "i853-claude-unknown-test-writer-r2"):
            with self.subTest(name=name), mock.patch.object(drive, "MACHINE", "remote"), \
                    redirect_stderr(io.StringIO()) as stderr:
                args = drive.start_args("claude", name, worker=True, shell_guard="guard-shell",
                                        settings_file="remote.json")
                self.assertEqual(args, ["--permission-mode", "auto", "--disallowedTools", "SendMessage",
                                        "-n", name, "--settings", "remote.json"])
                self.assertTrue(stderr.getvalue().strip(), "遠端未知角色未顯示警告")

    def test_malformed_prefix_warns_and_keeps_full_tools(self):
        for name in ("unknown-test-writer-r2", "sf-853-test-writer"):
            for machine in (None, "remote"):
                with self.subTest(name=name, machine=machine), mock.patch.object(drive, "MACHINE", machine), \
                        redirect_stderr(io.StringIO()) as stderr:
                    args = drive.start_args("claude", name, worker=True, shell_guard="guard-shell",
                                            settings_file="remote.json")
                    self.assertEqual(args[args.index("--disallowedTools") + 1], "SendMessage")
                    self.assertEqual(args.count("--settings"), 1)
                    for flag in SLIM_FLAGS:
                        self.assertNotIn(flag, args)
                    self.assertTrue(stderr.getvalue().strip(), "前綴不合法的名稱未顯示警告")
