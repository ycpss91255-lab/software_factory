import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


HOOKS = Path(__file__).resolve().parents[1] / "hooks"
ROLES = ("builder", "tester", "test_writer", "reviewer", "researcher")
COMMANDS = ("python3 -I -m unittest discover -s tests -p test_sample.py -k chosen",
            "python3 -I -m pytest tests/test_sample.py -k chosen",
            "pytest tests/test_sample.py -k chosen")


class LocalRolePolicyTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ws = Path(temp.name)
        self.tree = self.ws / "worktree/1234/example"
        (self.tree / "tests").mkdir(parents=True)
        (self.ws / ".box").mkdir()
        self.config = self.ws / "config.toml"
        self.entry = (f"python3 -I {self.ws}/.herdr-tracks/app/use/role_remote.py "
                      "--file tests/test_sample.py -k chosen")

    def guard(self, hook, role, command):
        agent = f"sf-i1234-{role.replace('_', '-')}"
        env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "1234",
               "HERDR_TRACKS_ROLE": role, "HERDR_TRACKS_AGENT_NAME": agent,
               "HERDR_TRACKS_WS": str(self.ws), "HERDR_TRACKS_WORKTREE": str(self.tree),
               "HERDR_TRACKS_CONFIG": str(self.config)}
        args = [sys.executable, "-I", str(HOOKS / hook)]
        if hook == "edit_scope_guard.py":
            args += ["--role", role, "--worktree", str(self.tree), "--ws", str(self.ws),
                     "--box", str(self.ws / ".box"), "--agent", agent]
        payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash", "cwd": str(self.tree),
                   "tool_input": {"command": command}}
        return subprocess.run(args, cwd=self.tree, env=env, input=json.dumps(payload),
                              capture_output=True, text=True)

    def test_roles_use_managed_entry_without_remote_runner(self):
        for setting in ("", "[local_test]\nmax_parallel=2\n"):
            self.config.write_text(setting)
            for hook in ("policy_guard.py", "edit_scope_guard.py"):
                for role in ROLES:
                    for command in COMMANDS:
                        with self.subTest(setting=setting, hook=hook, role=role, direct=command):
                            result = self.guard(hook, role, command)
                            self.assertEqual(result.returncode, 2, result.stderr)
                            self.assertIn(self.entry, result.stderr)
                    with self.subTest(setting=setting, hook=hook, role=role, entry=self.entry):
                        result = self.guard(hook, role, self.entry)
                        self.assertEqual(result.returncode, 0, result.stderr)
