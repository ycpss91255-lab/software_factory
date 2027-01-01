import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
import tempfile
import unittest


TRACKS = Path(__file__).resolve().parents[1]


class UpgradeConfigGuard(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name).resolve()
        self.ws = root / "ws"
        (self.ws / ".box").mkdir(parents=True)
        self.config = self.ws / "sf.toml"
        self.config.touch()
        self.entry = shlex.join(["python3", "-I", str(TRACKS / "init/init.py"), "--ws", str(self.ws)])
        self.configured = f"{self.entry} --config {shlex.quote(str(self.config))}"

    def guard(self, command, role="coordinator"):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_ROLE=role, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=str(self.ws),
                   HERDR_TRACKS_BOX=str(self.ws / ".box"))
        event = {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                 "cwd": str(self.ws), "tool_input": {"command": command}}
        return subprocess.run([sys.executable, "-I", TRACKS / "hooks/policy_guard.py"],
                              cwd=self.ws, env=env, input=json.dumps(event),
                              capture_output=True, text=True, timeout=10)

    def test_only_coordinator_can_upgrade_with_optional_workspace_config(self):
        for entry in (self.entry, self.configured):
            command = f"{entry} --delegated-upgrade"
            for role in ("coordinator", "lead", "builder", "tester", "reviewer"):
                with self.subTest(role=role, command=command):
                    result = self.guard(command, role)
                    self.assertEqual(result.returncode, 0 if role == "coordinator" else 2, result.stderr)
            for suffix in (" --json", " | cat"):
                with self.subTest(command=command, suffix=suffix):
                    self.assertEqual(self.guard(command + suffix).returncode, 2)
            for flags in ("--apply --grant-upgrade", "--revoke-upgrade", "--restore-upgrade backup"):
                with self.subTest(entry=entry, flags=flags):
                    self.assertEqual(self.guard(f"{entry} {flags}").returncode, 2)
        outside = self.ws.parent / "ws-other.toml"
        outside.touch()
        for path in (outside, self.ws / ".." / outside.name):
            with self.subTest(path=path):
                command = f"{self.entry} --config {shlex.quote(str(path))} --delegated-upgrade"
                self.assertEqual(self.guard(command).returncode, 2)

    def test_upgrade_rejects_workspace_symlink_to_external_config(self):
        outside = self.ws.parent / "other.toml"
        outside.touch()
        link = self.ws / "linked.toml"
        link.symlink_to(outside)
        result = self.guard(f"{self.entry} --config {shlex.quote(str(link))} --delegated-upgrade")
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_upgrade_rejects_relative_config(self):
        result = self.guard(f"{self.entry} --config sf.toml --delegated-upgrade")
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_upgrade_rejects_second_command_after_newline(self):
        result = self.guard(f"{self.configured} --delegated-upgrade\ncat sf.toml")
        self.assertEqual(result.returncode, 2, result.stderr)

    def test_same_command_without_upgrade_flag_is_allowed(self):
        for entry in (self.entry, self.configured):
            for role in ("coordinator", "lead", "builder", "tester", "reviewer"):
                with self.subTest(role=role, entry=entry):
                    result = self.guard(entry, role)
                    self.assertEqual(result.returncode, 0, result.stderr)
            for suffix in (" --json", " | cat"):
                with self.subTest(entry=entry, suffix=suffix):
                    result = self.guard(entry + suffix)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_outside_config_cannot_be_hidden_by_argument_form(self):
        outside = self.ws.parent / "other.toml"
        outside.touch()
        path = shlex.quote(str(outside))
        for command in (f"{self.entry} --config={path}", f"{self.configured} --config {path}",
                        f"{self.entry} --config {shlex.quote(str(self.ws))}/$NAME"):
            with self.subTest(command=command):
                self.assertEqual(self.guard(f"{command} --delegated-upgrade").returncode, 2)

    def test_denial_shows_a_complete_usable_upgrade_command(self):
        result = self.guard(f"{self.configured} --json --delegated-upgrade")
        self.assertEqual(result.returncode, 2, result.stderr)
        commands = [f"{entry} --delegated-upgrade" for entry in (self.entry, self.configured)]
        self.assertTrue(any(command in result.stderr for command in commands), result.stderr)

    def test_every_denial_reason_shows_a_usable_upgrade_command(self):
        outside = shlex.quote(str(self.ws.parent / "other.toml"))
        usable = [f"{entry} --delegated-upgrade" for entry in (self.entry, self.configured)]
        for command in (f"{self.entry} --config {outside} --delegated-upgrade",
                        f"cat sf.toml | {self.entry} --json --delegated-upgrade",
                        f"{self.entry} --grant-upgrade"):
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertTrue(any(line in result.stderr for line in usable), result.stderr)

    def test_documented_upgrade_command_is_allowed(self):
        guide = TRACKS.parent / "skills/tdd-workflow-init/references/install.md"
        documented = re.findall(r"`(python3 [^`\n]*--delegated-upgrade[^`\n]*)`", guide.read_text(encoding="utf-8"))
        self.assertTrue(documented)
        for command in documented:
            for name, path in (("<clone>", TRACKS.parent), ("<ws>", self.ws), ("<config>", self.config)):
                command = command.replace(name, shlex.quote(str(path)))
            with self.subTest(command=command):
                result = self.guard(command)
                self.assertEqual(result.returncode, 0, result.stderr)
