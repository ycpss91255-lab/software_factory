import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


GUARD = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class RolePolicyTest(unittest.TestCase):
    def test_remote_policy_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            tree.mkdir(parents=True)
            (ws / ".box").mkdir()
            config = ws / "config.toml"
            entry = ws / ".herdr-tracks/app/use/role_test.py"
            replacement = f"python3 -I {entry} --file tests/test_sample.py -k chosen"

            def guard(command, role):
                payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "cwd": str(tree), "tool_input": {"command": command}}
                env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1",
                       "HERDR_TRACKS_ROLE": role, "HERDR_TRACKS_ISSUE": "1227",
                       "HERDR_TRACKS_WS": tmp, "HERDR_TRACKS_WORKTREE": str(tree),
                       "HERDR_TRACKS_CONFIG": str(config)}
                return subprocess.run([sys.executable, "-I", str(GUARD)], cwd=tree,
                                      env=env, input=json.dumps(payload), capture_output=True, text=True)

            commands = ("python3 -I -m unittest discover -s tests -p test_sample.py -k chosen",
                        "python3 -I -m pytest tests/test_sample.py -k chosen",
                        "pytest tests/test_sample.py -k chosen")
            for role in ("builder", "tester", "test_writer"):
                config.write_text("")
                for command in commands:
                    with self.subTest(role=role, local=command):
                        local = guard(command, role)
                        self.assertEqual(local.returncode, 0, local.stderr)
                config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                                  'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
                for command in commands:
                    with self.subTest(role=role, remote=command):
                        denied = guard(command, role)
                        self.assertEqual(denied.returncode, 2, denied.stderr)
                        self.assertIn(replacement, denied.stderr)
                with self.subTest(role=role, entry=replacement):
                    allowed = guard(replacement, role)
                    self.assertEqual(allowed.returncode, 0, allowed.stderr)
