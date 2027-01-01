import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


GUARD = Path(__file__).resolve().parents[1] / "hooks" / "policy_guard.py"


class RolePolicyTest(unittest.TestCase):
    def test_claude_writer_remote(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            (tree / "tests").mkdir(parents=True)
            box = ws / ".box"
            box.mkdir()
            config = ws / "config.toml"
            config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                              'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
            args = [sys.executable, "-I", GUARD.with_name("edit_scope_guard.py"),
                    "--role", "test_writer", "--worktree", tree, "--ws", ws,
                    "--box", box, "--agent", "sf-i1227-test-writer-r3"]
            env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1",
                   "HERDR_TRACKS_ISSUE": "1227", "HERDR_TRACKS_WS": tmp,
                   "HERDR_TRACKS_AGENT_NAME": "sf-i1227-test-writer-r3",
                   "HERDR_TRACKS_CONFIG": str(config)}
            entry = f"python3 -I {ws}/.herdr-tracks/app/use/role_remote.py"
            for command in ("python3 -I -m unittest discover -s tests -p test_sample.py -k chosen",
                            "python3 -I -m pytest tests/test_sample.py -k chosen",
                            "pytest tests/test_sample.py -k chosen"):
                with self.subTest(command=command):
                    payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                               "cwd": str(tree), "tool_input": {"command": command}}
                    result = subprocess.run(args, cwd=tree, env=env, input=json.dumps(payload),
                                            capture_output=True, text=True)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(f"{entry} --file tests/test_sample.py -k chosen", result.stderr)

    def test_claude_roles_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            (tree / "tests").mkdir(parents=True)
            box = ws / ".box"
            box.mkdir()
            config = ws / "config.toml"
            entry = f"python3 -I {ws}/.herdr-tracks/app/use/role_remote.py --file tests/test_sample.py -k chosen"
            replay = (f"python3 -I {GUARD.parents[1]}/tools/accept.py --replay --worktree {tree} "
                      f"--branch feat/1227-example --base origin/agent --box {box}")

            def guard(command, role):
                agent = f"sf-i1227-{role.replace('_', '-')}"
                env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "1227",
                       "HERDR_TRACKS_WS": tmp, "HERDR_TRACKS_AGENT_NAME": agent,
                       "HERDR_TRACKS_CONFIG": str(config)}
                payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "cwd": str(tree), "tool_input": {"command": command}}
                return subprocess.run(
                    [sys.executable, "-I", GUARD.with_name("edit_scope_guard.py"), "--role", role,
                     "--worktree", tree, "--ws", ws, "--box", box, "--agent", agent],
                    cwd=tree, env=env, input=json.dumps(payload), capture_output=True, text=True)

            commands = ("python3 -I -m unittest discover -s tests -p test_sample.py -k chosen",
                        "python3 -I -m pytest tests/test_sample.py -k chosen",
                        "pytest tests/test_sample.py -k chosen")
            for role in ("builder", "tester", "test_writer"):
                config.write_text("")
                for command in commands:
                    with self.subTest(role=role, local=command):
                        result = guard(command, role)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn(entry, result.stderr)
                config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                                  'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
                for command in commands:
                    with self.subTest(role=role, remote=command):
                        result = guard(command, role)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertIn(entry, result.stderr)
                with self.subTest(role=role, entry=entry):
                    result = guard(entry, role)
                    self.assertEqual(result.returncode, 0, result.stderr)
            with self.subTest(replay=replay):
                result = guard(replay, "tester")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_agy_roles_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            (tree / "tests").mkdir(parents=True)
            box = ws / ".box"
            box.mkdir()
            config = ws / "config.toml"
            entry = f"python3 -I {ws}/.herdr-tracks/app/use/role_remote.py --file tests/test_sample.py -k chosen"

            def guard(command, role):
                agent = f"sf-i1227-{role.replace('_', '-')}"
                scope = "" if role == "builder" else (
                    f"python3 -I {GUARD.with_name('edit_scope_guard.py')} --role {role} "
                    f"--worktree {tree} --box {box} --ws {ws} --agent {agent}")
                env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1", "HERDR_TRACKS_ISSUE": "1227",
                       "HERDR_TRACKS_WS": tmp, "HERDR_TRACKS_AGENT_NAME": agent,
                       "HERDR_TRACKS_CONFIG": str(config), "HERDR_TRACKS_EDIT_GUARD": scope}
                payload = {"hookEventName": "PreToolUse", "cwd": str(tree),
                           "toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
                result = subprocess.run(
                    [sys.executable, "-I", GUARD.with_name("gh_explicit_account.py"), "--agy"],
                    cwd=tree, env=env, input=json.dumps(payload), capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                return result.stdout.strip()

            commands = ("python3 -I -m unittest discover -s tests -p test_sample.py -k chosen",
                        "python3 -I -m pytest tests/test_sample.py -k chosen",
                        "pytest tests/test_sample.py -k chosen")
            for role in ("builder", "tester", "test_writer"):
                config.write_text("")
                for command in commands:
                    with self.subTest(role=role, local=command):
                        output = guard(command, role)
                        self.assertTrue(output, "agy 的本機測試未收到拒絕決定")
                        response = json.loads(output)
                        self.assertEqual(response["decision"], "deny")
                        self.assertIn(entry, response["reason"])
                config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                                  'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
                for command in commands:
                    with self.subTest(role=role, remote=command):
                        output = guard(command, role)
                        self.assertTrue(output, "agy 的本機測試未收到拒絕決定")
                        response = json.loads(output)
                        self.assertEqual(response["decision"], "deny")
                        self.assertIn(entry, response["reason"])
                with self.subTest(role=role, entry=entry):
                    self.assertEqual(guard(entry, role), "")

    def test_remote_policy_compound(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            (tree / "tests").mkdir(parents=True)
            (ws / ".box").mkdir()
            config = ws / "config.toml"
            entry = f"python3 -I {ws}/.herdr-tracks/app/use/role_remote.py"
            chosen = f"{entry} --file tests/test_sample.py"

            def guard(command):
                payload = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                           "cwd": str(tree), "tool_input": {"command": command}}
                env = {"PATH": os.defpath, "HERDR_TRACKS_AGENT": "1",
                       "HERDR_TRACKS_ROLE": "builder", "HERDR_TRACKS_ISSUE": "1227",
                       "HERDR_TRACKS_WS": tmp, "HERDR_TRACKS_WORKTREE": str(tree),
                       "HERDR_TRACKS_CONFIG": str(config)}
                return subprocess.run([sys.executable, "-I", str(GUARD)], cwd=tree,
                                      env=env, input=json.dumps(payload), capture_output=True, text=True)

            local = "python3 -I -m unittest discover -s tests -p test_sample.py"
            commands = ((f"{local} -q", chosen),
                        (f"set -o pipefail; {local} 2>&1 | tail -n 20", chosen),
                        ("cd tests && python3 -I -m unittest discover -p test_sample.py", entry))
            config.write_text('[forge]\nfull_suite_command = "test-all"\n')
            for command, replacement in commands:
                with self.subTest(local=command):
                    result = guard(command)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(replacement, result.stderr)
            config.write_text('[remote_test]\nssh_target="runner"\ntmp_dir="/tmp/suites"\n'
                              'max_parallel=2\ntmpfs_mb=1024\nmemory_mb=512\n')
            for command, replacement in commands:
                with self.subTest(remote=command):
                    result = guard(command)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertIn(replacement, result.stderr)
            piped = f"set -o pipefail; {chosen} 2>&1 | tail -n 20"
            with self.subTest(entry=piped):
                result = guard(piped)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_remote_policy_switch(self):
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp)
            tree = ws / "worktree/1227/example"
            tree.mkdir(parents=True)
            (ws / ".box").mkdir()
            config = ws / "config.toml"
            entry = ws / ".herdr-tracks/app/use/role_remote.py"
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
                        self.assertEqual(local.returncode, 2, local.stderr)
                        self.assertIn(replacement, local.stderr)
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
