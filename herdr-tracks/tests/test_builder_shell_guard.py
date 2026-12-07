import json
import os
import subprocess
import sys
import unittest

import _paths  # noqa: F401

AGENT = "i7-claude-builder"
HOOK = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "hooks", "edit_scope_guard.py")


class BuilderShellHookTest(unittest.TestCase):
    def setUp(self):
        self.tmp = os.path.realpath(_paths.tmpdir())
        self.ws = os.path.join(self.tmp, "p_ws")
        self.box = os.path.join(self.ws, ".box")
        self.wt = os.path.join(self.ws, "worktree", "7", "demo")
        os.makedirs(self.box)
        os.makedirs(self.wt)

    def bash(self, cmd):
        argv = [sys.executable, "-I", HOOK, "--role", "builder", "--worktree", self.wt, "--box", self.box,
                "--ws", self.ws, "--agent", AGENT]
        data = {"tool_name": "Bash", "tool_input": {"command": cmd}, "cwd": self.wt}
        p = subprocess.run(argv, input=json.dumps(data), capture_output=True, text=True, timeout=60)
        return p.returncode, p.stderr

    def test_builder_raw_git_commit_is_blocked_pointing_to_commit_tdd(self):
        for cmd in ("git commit -m x", f"git -C {self.wt} commit -qm x", "sed -i s/a/b/ x.py"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 2, f"{cmd}: {err}")
            self.assertTrue(err.startswith("已擋下"), err)
        self.assertIn("commit_tdd.py", self.bash("git commit -m x")[1])

    def test_builder_allowed_commands_pass(self):
        script = os.path.join(os.path.dirname(HOOK), "..", "use", "commit_tdd.py")
        for cmd in ("ls -la", "git add a.py", "git merge origin/agent", "python3 -I -m unittest discover -s tests",
                    f"python3 -I {script} --worktree {self.wt} --message-file {self.box}/m.txt"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 0, f"{cmd}: {err}")


if __name__ == "__main__":
    unittest.main()
