import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401

AGENT = "i7-claude-test-writer-r2"
HASH = "0123456789abcdef"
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

    def hook(self, data, role="test_writer"):
        argv = [sys.executable, "-I", HOOK, "--role", role, "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", AGENT]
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

    def test_unparseable_input_is_blocked(self):
        self.blocked(self.hook("not json"))
        self.blocked(self.hook({"tool_name": "Write", "tool_input": {}}))
        self.blocked(self.hook({"tool_name": "Edit", "tool_input": "x"}))


if __name__ == "__main__":
    unittest.main()
