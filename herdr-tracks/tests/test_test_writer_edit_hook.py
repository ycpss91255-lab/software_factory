import json
import os
import shlex
import subprocess
import sys
import types
import unittest
from unittest import mock

import _paths  # noqa: F401
from fake_herdr import recording_herdr
import herdr_drive as hd  # noqa: E402
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402

AGENT = "i7-claude-test-writer-r2"
HASH = "0123456789abcdef"
EDIT_TOOLS = {"Write", "Edit", "MultiEdit", "NotebookEdit"}
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "edit_scope_guard.py")


class HookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.box)
        os.makedirs(os.path.join(self.wt, "tests"))
        with open(os.path.join(self.box, f"{AGENT}.state.json"), "w") as f:
            json.dump({"hash": HASH, "phase": "submitted", "fixes": 0}, f)

    def hook(self, data, role="test_writer", extra=()):
        argv = [sys.executable, "-I", HOOK, "--role", role, "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", AGENT, *extra]
        text = data if isinstance(data, str) else json.dumps(data)
        p = subprocess.run(argv, input=text, capture_output=True, text=True, timeout=60)
        return p.returncode, p.stderr

    def edit(self, path, tool="Write", key="file_path"):
        return self.hook({"tool_name": tool, "tool_input": {key: path}, "cwd": self.wt})

    def blocked(self, res, needle="已擋下"):
        rc, err = res
        self.assertEqual(rc, 2, err)
        self.assertTrue(err.startswith("已擋下"), err)
        self.assertIn(needle, err)

    def test_test_writer_writing_an_implementation_file_is_blocked(self):
        for tool in ("Write", "Edit", "MultiEdit"):
            self.blocked(self.edit(os.path.join(self.wt, "src", "a.py"), tool), "測試檔")

    def test_notebook_edit_outside_tests_is_blocked(self):
        self.blocked(self.edit(os.path.join(self.wt, "nb.ipynb"), "NotebookEdit", "notebook_path"), "測試檔")

    def test_relative_path_is_resolved_against_the_session_cwd(self):
        self.blocked(self.edit("src/a.py"), "測試檔")
        self.assertEqual(self.edit("tests/test_a.py")[0], 0)

    def test_test_writer_writing_a_test_file_is_allowed(self):
        self.assertEqual(self.edit(os.path.join(self.wt, "tests", "test_a.py"))[0], 0)

    def test_own_result_and_commit_message_are_allowed(self):
        self.assertEqual(self.edit(os.path.join(self.box, f"{AGENT}.{HASH}.result.json"))[0], 0)
        self.assertEqual(self.edit(os.path.join(self.box, "i7-commit-msg.txt"))[0], 0)

    def test_writing_outside_the_worktree_and_box_is_blocked(self):
        self.blocked(self.edit(os.path.join(self.ws, "src", "a.py")))

    def test_other_tools_pass_through(self):
        self.assertEqual(self.hook({"tool_name": "Bash", "tool_input": {"command": "ls"}})[0], 0)
        self.assertEqual(self.hook({"tool_name": "Read", "tool_input": {"file_path": "/etc/hostname"}})[0], 0)

    def test_internal_errors_block_instead_of_passing_the_edit_through(self):
        data = {"tool_name": "Edit", "tool_input": {"file_path": os.path.join(self.wt, "tests", "test_a.py")}}
        self.blocked(self.hook(data, extra=("--policy", os.path.join(self.tmp, "missing.toml"))))
        self.blocked(self.hook(dict(data, cwd=7)))

    def test_unparseable_input_is_blocked(self):
        self.blocked(self.hook("not json"))
        self.blocked(self.hook({"tool_name": "Write", "tool_input": {}}))
        self.blocked(self.hook({"tool_name": "Edit", "tool_input": "x"}))


def settings_of(argv):
    argv = list(argv)
    vals = [argv[i + 1] for i, x in enumerate(argv[:-1]) if x == "--settings"]
    return [json.loads(v) for v in vals]


class StartArgsTest(unittest.TestCase):
    CMD = "python3 -I /s/herdr-tracks/hooks/edit_scope_guard.py --role test_writer --worktree /w"

    def test_claude_gets_the_guard_in_the_single_settings_object(self):
        [st] = settings_of(hd.start_args("claude", "n", edit_guard=self.CMD))
        self.assertIs(st["promptSuggestionEnabled"], False)
        [entry] = st["hooks"]["PreToolUse"]
        self.assertEqual(set(entry["matcher"].split("|")), EDIT_TOOLS)
        self.assertEqual(entry["hooks"], [{"type": "command", "command": self.CMD}])

    def test_without_a_guard_the_settings_are_unchanged(self):
        self.assertEqual(hd.start_args("claude", "n"), ["--permission-mode", "auto", "-n", "n", *hd.NO_SUGGEST_ARGS])

    def test_ensure_agent_passes_the_guard_to_claude(self):
        a = types.SimpleNamespace(name=AGENT, kind="claude", use_pane="p1", tab=None, split_in=None, gh_user="u",
                                  cwd="/w", workspace="w1", model=None, effort=None, edit_guard=self.CMD)
        calls = []
        with mock.patch.object(hd, "agent_status", return_value=None), \
                mock.patch.object(hd, "herdr", side_effect=recording_herdr(calls)), \
                mock.patch.object(hd.time, "sleep"):
            hd.ensure_agent(a)
        start = [c for c in calls if c[:2] == ("agent", "start")][0]
        [st] = settings_of(start[start.index("--") + 1:])
        self.assertEqual(st["hooks"]["PreToolUse"][0]["hooks"][0]["command"], self.CMD)


class LeadWiringTest(unittest.TestCase):
    def test_claude_test_writer_is_started_with_the_edit_guard(self):
        tmp = _paths.tmpdir()
        r, d, _ = make(tmp, drive=chain_drive(), resolved=CHAIN)
        r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        guard = val(calls["i7-claude-test-writer-r2"], "--edit-guard")
        self.assertTrue(guard)
        argv = shlex.split(guard)
        self.assertEqual(os.path.realpath(argv[2]), os.path.realpath(HOOK))
        self.assertEqual(val(argv, "--role"), "test_writer")
        self.assertEqual(val(argv, "--worktree"), r.wt_path)
        self.assertEqual(val(argv, "--box"), r.box)
        self.assertEqual(val(argv, "--ws"), r.ws)
        self.assertEqual(val(argv, "--agent"), "i7-claude-test-writer-r2")

    def test_codex_writer_and_builder_get_no_claude_guard(self):
        tmp = _paths.tmpdir()
        r, d, _ = make(tmp, drive=chain_drive(), resolved=CHAIN)
        r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        self.assertIsNone(val(calls["i7-codex-test-writer"], "--edit-guard"))
        self.assertIsNone(val(calls["i7-codex-builder"], "--edit-guard"))


if __name__ == "__main__":
    unittest.main()
