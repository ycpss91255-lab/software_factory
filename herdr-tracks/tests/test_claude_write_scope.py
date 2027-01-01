import json
import os
import shlex
import subprocess
import sys
import unittest
from pathlib import Path

import _paths
import test_lead_run as lead
from test_review_box_add_dir import flag


class ClaudeScopeTest(unittest.TestCase):
    def setUp(self):
        self.runner, self.drive, _ = lead.make(_paths.tmpdir())
        self.drive.on("i7", lead.ok(lead.GOOD_BUILD))
        self.wt = Path(self.runner.wt_path)
        self.wt.mkdir(parents=True, exist_ok=True)
        self.box = Path(self.runner.box)
        self.box.mkdir(parents=True, exist_ok=True)

    def start(self, role, name):
        self.runner._step(name, "claude", "worker", role, "task", lead.lead_run.BUILD_SCHEMA)

    def guard(self, option, role, name):
        argv = self.drive.calls[-1]
        if option not in argv:
            with self.subTest(guard=option):
                self.fail(f"missing {option}")
            hook = Path(__file__).resolve().parents[1] / "hooks" / "edit_scope_guard.py"
            return [sys.executable, "-I", str(hook), "--role", role, "--agent", name,
                    "--worktree", str(self.wt), "--box", str(self.box), "--ws", self.runner.ws]
        cmd = shlex.split(flag(argv, option))
        self.assertEqual(os.path.basename(cmd[2]), "edit_scope_guard.py")
        self.assertEqual(flag(cmd, "--role"), role)
        self.assertEqual(flag(cmd, "--agent"), name)
        self.assertEqual(flag(cmd, "--worktree"), str(self.wt))
        self.assertEqual(flag(cmd, "--box"), str(self.box))
        return cmd

    def check(self, cmd, tool, value, expected):
        key = "command" if tool == "Bash" else "file_path"
        data = {"tool_name": tool, "tool_input": {key: str(value)}, "cwd": str(self.wt)}
        result = subprocess.run(cmd, input=json.dumps(data), capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, expected, result.stderr)
        if expected == 2:
            self.assertIn("已擋下", result.stderr)

    def test_researcher_writes_only_current_handoff(self):
        name = "i7-claude-research"
        self.start("research", name)
        (self.box / f"{name}.state.json").write_text(json.dumps({"hash": "0123456789abcdef"}))
        cmd = self.guard("--edit-guard", "researcher", name)
        for path, rc in (
            (self.wt / "calc.py", 2),
            (self.box / f"{name}.0123456789abcdef.result.json", 0),
            (self.box / f"{name}.0123456789abcdef.comment.md", 0),
            (self.box / f"{name}.aaaaaaaaaaaaaaaa.result.json", 2),
            (self.box / "i7-claude-builder.0123456789abcdef.comment.md", 2),
            (self.box / "notes.md", 2),
        ):
            with self.subTest(path=path.name):
                self.check(cmd, "Write", path, rc)

    def test_researcher_commands_are_read_only(self):
        name = "i7-claude-research"
        self.start("research", name)
        cmd = self.guard("--shell-guard", "researcher", name)
        self.check(cmd, "Bash", "git status", 0)
        self.check(cmd, "Bash", "touch calc.py", 2)

    def test_builder_write_and_edit_scope(self):
        name = "i7-claude-builder"
        self.start("coding", name)
        cmd = self.guard("--edit-guard", "builder", name)
        red = self.wt / "tests" / "test_calc.py"
        red.parent.mkdir(exist_ok=True)
        red.write_text("def test_calc(): assert calc() == 1\n")
        for tool in ("Write", "Edit"):
            for path, rc in (
                (self.wt / "calc.py", 0),
                (self.box / "tmp" / "7" / name / "notes.md", 0),
                (Path(self.runner.ws) / "src" / "calc.py", 2),
                (red, 2),
            ):
                with self.subTest(tool=tool, path=path.relative_to(path.parents[1])):
                    self.check(cmd, tool, path, rc)

    def test_builder_cannot_edit_red_test_by_relative_path_or_symlink(self):
        name = "i7-claude-builder"
        self.start("coding", name)
        cmd = self.guard("--edit-guard", "builder", name)
        red = self.wt / "tests" / "test_calc.py"
        red.parent.mkdir(exist_ok=True)
        red.write_text("def test_calc(): assert calc() == 1\n")
        (self.wt / "linked.py").symlink_to(red)
        for path, rc in (("calc.py", 0), ("tests/test_calc.py", 2), (self.wt / "linked.py", 2)):
            with self.subTest(path=os.path.basename(path)):
                self.check(cmd, "Edit", path, rc)

    def test_builder_keeps_writing_handoff_and_commit_message(self):
        name = "i7-claude-builder"
        self.start("coding", name)
        (self.box / f"{name}.state.json").write_text(json.dumps({"hash": "0123456789abcdef"}))
        cmd = self.guard("--edit-guard", "builder", name)
        for path, rc in (
            (self.box / f"{name}.0123456789abcdef.result.json", 0),
            (self.box / f"{name}.0123456789abcdef.comment.md", 0),
            (self.box / "i7-commit-msg.txt", 0),
            (self.box / "i7-claude-tester-r1.0123456789abcdef.result.json", 2),
        ):
            with self.subTest(path=path.name):
                self.check(cmd, "Write", path, rc)

    def test_unknown_role_never_starts(self):
        try:
            self.start("new_role", "i7-claude-new-role")
        except (ValueError, RuntimeError):
            pass
        self.assertFalse(self.drive.calls, "unguarded role reached drive")
