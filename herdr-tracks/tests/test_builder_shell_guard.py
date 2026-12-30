import json
import os
import shlex
import subprocess
import sys
import unittest

import _paths  # noqa: F401
from test_lead_run import make  # noqa: E402
from test_red_by_tester_chain import CHAIN, chain_drive, val  # noqa: E402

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
        for cmd in ("ls -la", "git add a.py", "git merge origin/agent", "python3 -I -m unittest discover -s tests -p test_a.py",
                    f"python3 -I {script} --worktree {self.wt} --message-file {self.box}/m.txt"):
            rc, err = self.bash(cmd)
            self.assertEqual(rc, 0, f"{cmd}: {err}")


class ClaudeBuilderWiringTest(unittest.TestCase):
    def test_claude_builder_is_started_with_a_builder_shell_guard_only(self):
        resolved = json.loads(json.dumps(CHAIN))
        resolved["roles"]["coding"] = "claude"
        r, d, _ = make(_paths.tmpdir(), drive=chain_drive(), resolved=resolved)
        r.verify(7)
        calls = {val(c, "--name"): c for c in d.calls}
        argv = calls[AGENT]
        self.assertIsNone(val(argv, "--edit-guard"))
        guard = val(argv, "--shell-guard")
        self.assertTrue(guard)
        g = shlex.split(guard)
        self.assertEqual(os.path.realpath(g[2]), os.path.realpath(HOOK))
        self.assertEqual(val(g, "--role"), "builder")
        self.assertEqual(val(g, "--worktree"), r.wt_path)
        self.assertEqual(val(g, "--agent"), AGENT)


if __name__ == "__main__":
    unittest.main()
