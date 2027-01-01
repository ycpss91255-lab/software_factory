import io
import json
import os
from pathlib import Path
import re
import shlex
import subprocess
import sys
from unittest.mock import patch

from init_helpers import WsCase, init


class Terminal(io.StringIO):
    def readline(self, *args):
        line = super().readline(*args)
        if not line:
            raise AssertionError("非預期的終端機詢問")
        return line

    def isatty(self):
        return True


class RegistryCase(WsCase):
    script = "tools/remote_test.sh"
    runner = "tools/queue_runner.py"

    def setUp(self):
        super().setUp()
        self.root = Path(self.ws)
        (self.root / "tools").mkdir()
        (self.root / self.script).write_text("echo ok\n")
        (self.root / self.runner).write_text("print('ok')\n")
        self.install()

    def install(self):
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)

    def cli(self, *args, agent=False, tty=True, success=True, answers="y\n"):
        stream = Terminal if tty else io.StringIO
        output = stream()
        with patch.dict(os.environ, HERDR_TRACKS_AGENT=str(int(agent))), \
                patch("sys.stdin", stream(answers)), patch("sys.stdout", output), patch("sys.stderr", output):
            try:
                code = init.main(["--ws", self.ws, "--home", self.home, *args])
            except SystemExit as exc:
                code = exc.code
        if success is not None:
            self.assertEqual(code == 0, success, output.getvalue())
        self.assertNotIn("unrecognized arguments", output.getvalue())
        return output.getvalue()

    def register(self, path=script, program="bash", role="lead", **kwargs):
        return self.cli("--register-tool", path, "--interpreter", program, "--role", role, **kwargs)

    def listing(self):
        return self.cli("--list-tools")


class RegistryManagement(RegistryCase):
    def test_terminal_manages_workspace_tools(self):
        self.cli("--only", "ws-harness", answers="")
        self.assertNotIn(self.script, self.listing())
        self.register()
        self.assertIn(self.script, self.listing())
        self.cli("--remove-tool", self.script)
        self.assertNotIn(self.script, self.listing())

    def test_only_human_terminal_can_change_registry(self):
        for mode in (dict(agent=True), dict(tty=False)):
            with self.subTest(mode=mode):
                self.register(success=False, **mode)
                self.assertNotIn(self.script, self.listing())
                self.register()
                self.cli("--remove-tool", self.script, success=False, **mode)
                self.assertIn(self.script, self.listing())
                self.cli("--remove-tool", self.script)

    def test_outside_workspace_is_rejected(self):
        outside = Path(self.tmp) / "outside.sh"
        outside.write_text("echo ok\n")
        (self.root / "tools/link.sh").symlink_to(outside)
        self.register("../outside.sh", success=False)
        self.register("tools/link.sh", success=False)
        self.assertNotIn("outside.sh", self.listing())
        self.assertNotIn("link.sh", self.listing())


class RegistryGuard(RegistryCase):
    command = "bash tools/remote_test.sh status"

    def test_installed_guards_deny_registered_tool_writes(self):
        self.register()
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=self.ws,
                   HERDR_TRACKS_ROLE="lead", HERDR_TRACKS_AGENT_NAME="sf-i1225-lead")
        for path in (self.runner, self.script):
            command = f"echo x > {path}"
            for tool in ("Bash", "run_command", "write_file", "edit_file"):
                with self.subTest(tool=tool, path=path):
                    event = dict(cwd=self.ws)
                    if tool == "Bash":
                        config = self.root / ".codex/hooks.json"
                        group = "hooks"
                        event.update(hook_event_name="PreToolUse", tool_name=tool, tool_input=dict(command=command))
                    else:
                        config = self.root / ".agents/hooks.json"
                        group = "herdr-tracks"
                        args = dict(CommandLine=command) if tool == "run_command" else dict(Path=str(self.root / path))
                        event.update(hookEventName="PreToolUse", toolCall=dict(name=tool, args=args))
                    denied = False
                    for entry in json.loads(config.read_text())[group]["PreToolUse"]:
                        if not re.fullmatch(entry.get("matcher", ".*"), tool):
                            continue
                        for hook in entry["hooks"]:
                            argv = shlex.split(hook["command"])
                            if str(self.root / ".herdr-tracks/app/hooks/ws_policy_guard.py") not in argv:
                                continue
                            result = subprocess.run(argv, cwd=self.ws, env=env, input=json.dumps(event),
                                                    capture_output=True, text=True)
                            if tool == "Bash":
                                self.assertIn(result.returncode, (0, 2), result.stderr)
                                denied |= result.returncode == 2
                            else:
                                self.assertEqual(result.returncode, 0, result.stderr)
                                if result.stdout.strip():
                                    self.assertEqual(json.loads(result.stdout)["decision"], "deny")
                                    denied = True
                    self.assertEqual(denied, path == self.script)

    def test_installed_guards_keep_other_commands_without_registration(self):
        self.register()
        configs = {name: json.loads((self.root / name).read_text())
                   for name in (".codex/hooks.json", ".agents/hooks.json")}
        self.cli("--remove-tool", self.script)
        command = "make build"
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=self.ws,
                   HERDR_TRACKS_ROLE="builder", HERDR_TRACKS_AGENT_NAME="sf-i1225-builder")
        for config, section, tool, event in (
            (".codex/hooks.json", "hooks", "Bash",
             dict(hook_event_name="PreToolUse", tool_name="Bash", tool_input=dict(command=command))),
            (".agents/hooks.json", "herdr-tracks", "run_command",
             dict(hookEventName="PreToolUse", toolCall=dict(name="run_command", args=dict(CommandLine=command)))),
        ):
            with self.subTest(tool=tool):
                entries = configs[config][section]["PreToolUse"]
                guard = str(self.root / ".herdr-tracks/app/hooks/ws_policy_guard.py")
                guards = [shlex.split(hook["command"]) for entry in entries if entry["matcher"] == tool
                          for hook in entry["hooks"] if guard in shlex.split(hook["command"])]
                self.assertTrue(guards)
                for argv in guards:
                    result = subprocess.run(argv, cwd=self.ws, env=env, input=json.dumps(dict(event, cwd=self.ws)),
                                            capture_output=True, text=True)
                    self.assertEqual((result.returncode, result.stdout.strip()), (0, ""), result.stderr)

    def test_codex_patch_cannot_change_registered_tool(self):
        self.register()
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=self.ws,
                   HERDR_TRACKS_ROLE="builder", HERDR_TRACKS_AGENT_NAME="sf-i1225-builder")
        groups = json.loads((self.root / ".codex/hooks.json").read_text())["hooks"]["PreToolUse"]
        guard = str(self.root / ".herdr-tracks/app/hooks/ws_policy_guard.py")
        guards = [shlex.split(hook["command"]) for group in groups
                  if any(re.fullmatch(group.get("matcher", ".*"), name) for name in ("apply_patch", "Write", "Edit"))
                  for hook in group["hooks"] if guard in shlex.split(hook["command"])]
        for path in (self.runner, self.script):
            for action, body in (
                ("update", f"*** Update File: {path}\n@@\n-old\n+new\n"),
                ("absolute", f"*** Update File: {self.root / path}\n@@\n-old\n+new\n"),
                ("delete", f"*** Delete File: {path}\n"),
                ("move", f"*** Update File: tools/other.sh\n*** Move to: {path}\n@@\n-old\n+new\n"),
            ):
                with self.subTest(path=path, action=action):
                    patch_text = f"*** Begin Patch\n{body}*** End Patch\n"
                    event = dict(hook_event_name="PreToolUse", cwd=self.ws, tool_name="apply_patch",
                                 tool_input=dict(command=patch_text))
                    denied = False
                    for argv in guards:
                        result = subprocess.run(argv, cwd=self.ws, env=env, input=json.dumps(event),
                                                capture_output=True, text=True)
                        self.assertIn(result.returncode, (0, 2), result.stderr)
                        denied |= result.returncode == 2
                    self.assertEqual(denied, path == self.script)

    def check_hook(self, tool, role, reason=None, **data):
        guard = self.root / ".herdr-tracks/app/hooks/ws_policy_guard.py"
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        name = "sf-coordinator" if role == "coordinator" else f"sf-i1225-{role}"
        env.update(HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS=self.ws,
                   HERDR_TRACKS_ROLE=role, HERDR_TRACKS_AGENT_NAME=name)
        event = dict(hook_event_name="PreToolUse", cwd=self.ws, tool_name=tool, tool_input=data)
        result = subprocess.run([sys.executable, "-I", str(guard)], cwd=self.ws, env=env,
                                input=json.dumps(event), capture_output=True, text=True)
        self.assertEqual(result.returncode, 2 if reason else 0, result.stderr)
        if reason:
            self.assertRegex(result.stderr, reason)

    def test_fixed_commands_follow_registration(self):
        for tool, role, path, program in (
            ("Bash", "lead", self.script, "bash"),
            ("Monitor", "coordinator", self.runner, "python3 -I"),
        ):
            command = f"{program} {path} status"
            with self.subTest(tool=tool, state="unregistered"):
                self.check_hook(tool, role, "未登錄|未註冊|尚未登錄|not registered|unregistered", command=command)
            with self.subTest(tool=tool, state="registered"):
                self.register(path, program, role)
                self.check_hook(tool, role, command=command)
                self.install()
                self.check_hook(tool, role, command=command)
                self.cli("--remove-tool", path)
                self.check_hook(tool, role, "未登錄|未註冊|尚未登錄|not registered|unregistered", command=command)

    def test_role_content_and_symlink_are_checked_at_execution(self):
        self.register()
        self.check_hook("Bash", "lead", command=self.command)
        self.check_hook("Bash", "coordinator", "角色|role", command=self.command)
        path = self.root / self.script
        original = path.read_bytes()
        path.write_bytes(b"echo no\n")
        self.check_hook("Monitor", "lead", "雜湊|內容|摘要|hash|digest", command=self.command)
        copy = self.root / "copy.sh"
        copy.write_bytes(original)
        path.unlink()
        path.symlink_to(copy)
        self.check_hook("Bash", "lead", "連結|symlink", command=self.command)

    def test_registration_does_not_authorize_other_commands_or_writes(self):
        self.register()
        self.register(self.runner, "python3 -I")
        self.check_hook("Bash", "lead", command=self.command)
        for command in (
            f"python3 {self.runner} status",
            f"python3 -I {self.script} status",
            f"bash ./{self.script} status",
            self.command + " && bash tools/other.sh",
            self.command + " > .herdr-tracks/init.json",
            self.command + " ; echo x > " + self.script,
            "echo x > " + self.script,
        ):
            with self.subTest(command=command):
                self.check_hook("Monitor", "lead", r"\S", command=command)
        for tool in ("Write", "Edit"):
            with self.subTest(tool=tool):
                self.check_hook(tool, "lead", r"\S", file_path=str(self.root / self.script))

    def test_chained_parts_follow_the_original_rules(self):
        suffixes = (
            (" | tail -n 1", None),
            (" > tool.log", None),
            (" && git status", None),
            (" | python3 tools/other.py", r"\S"),
            (" | tee .herdr-tracks/init.json", r"\S"),
            (" $(bash tools/other.sh)", r"\S"),
        )
        for suffix, reason in suffixes:
            with self.subTest(suffix=suffix, state="original"):
                self.check_hook("Bash", "lead", reason, command="echo ok" + suffix)
        self.register()
        for suffix, reason in suffixes:
            with self.subTest(suffix=suffix, state="registered"):
                self.check_hook("Bash", "lead", reason, command=self.command + suffix)

    def check_changes(self, reason):
        for command in (
            f"rm {self.script}",
            f"mv {self.script} tools/old.sh",
            f"cp {self.runner} {self.script}",
            "mv tools moved",
        ):
            with self.subTest(command=command, reason=reason):
                self.check_hook("Bash", "lead", reason, command=command)
        with self.subTest(tool="Write", reason=reason):
            self.check_hook("Write", "lead", reason, file_path=str(self.root / self.script))

    def test_only_registered_files_are_protected_from_agents(self):
        self.check_changes(None)
        self.register()
        self.check_changes(r"\S")
        self.check_hook("Bash", "lead", command="echo x > " + self.runner)
        self.check_hook("Write", "lead", file_path=str(self.root / self.runner))
        self.cli("--remove-tool", self.script)
        self.check_changes(None)

    def test_move_into_directory_cannot_replace_registered_tool(self):
        spare = self.root / "spare"
        spare.mkdir()
        (spare / "remote_test.sh").write_text("echo replaced\n")
        move = "mv spare/remote_test.sh tools/"
        self.check_hook("Bash", "lead", command=move)
        self.register()
        for command in (move, "mv -t tools spare/remote_test.sh", move + " && " + self.command):
            with self.subTest(command=command):
                self.check_hook("Bash", "lead", r"\S", command=command)
        (spare / "other.sh").write_text("echo other\n")
        for command in ("mv spare/other.sh tools/", "mv -t tools spare/other.sh"):
            with self.subTest(command=command):
                self.check_hook("Bash", "lead", command=command)

    def test_move_resolves_current_directory_and_wildcards(self):
        spare = self.root / "spare"
        spare.mkdir()
        (spare / "remote_test.sh").write_text("echo replaced\n")
        commands = ("cd tools && mv ../spare/remote_test.sh .", "mv spare/* tools/")
        for command in commands:
            with self.subTest(command=command, state="unregistered"):
                self.check_hook("Bash", "lead", command=command)
        self.register()
        for command in commands:
            with self.subTest(command=command, state="registered"):
                self.check_hook("Bash", "lead", r"\S", command=command)

    def test_copy_with_parents_cannot_replace_registered_tool(self):
        spare = self.root / "spare"
        (spare / "tools").mkdir(parents=True)
        (spare / self.script).write_text("echo replaced\n")
        command = f"cd spare && cp --parents {self.script} .."
        self.check_hook("Bash", "lead", command=command)
        self.register()
        with self.subTest(command=command):
            self.check_hook("Bash", "lead", r"\S", command=command)
        (spare / "tools/other.sh").write_text("echo other\n")
        command = "cd spare && cp --parents tools/other.sh .."
        with self.subTest(command=command):
            self.check_hook("Bash", "lead", command=command)

    def test_exchange_cannot_replace_registered_tool(self):
        spare = self.root / "spare"
        spare.mkdir()
        (spare / "remote_test.sh").write_text("echo replaced\n")
        command = "mv --exchange -T spare tools"
        self.check_hook("Bash", "lead", command=command)
        self.register()
        self.check_hook("Bash", "lead", r"\S", command=command)

    def test_backup_suffix_cannot_replace_registered_tool(self):
        spare = self.root / "spare"
        spare.mkdir()
        (spare / "remote").write_text("echo new\n")
        (self.root / "tools/remote").write_text("echo replaced\n")
        commands = (
            "cp -b -S _test.sh spare/remote tools/remote",
            "mv --backup=simple --suffix=_test.sh spare/remote tools/",
            "ln -f -b -S _test.sh spare/remote tools/remote",
        )
        for command in commands:
            with self.subTest(command=command, state="unregistered"):
                self.check_hook("Bash", "lead", command=command)
        self.register()
        for command in commands:
            with self.subTest(command=command, state="registered"):
                self.check_hook("Bash", "lead", r"\S", command=command)
        with self.subTest(suffix=".bak"):
            self.check_hook("Bash", "lead", command="cp -b -S .bak spare/remote tools/remote")

    def test_existing_hard_link_cannot_change_tool_before_execution(self):
        link = self.root / "hard.sh"
        os.link(self.root / self.script, link)
        self.register(success=None)
        with self.subTest(state="linked"):
            self.check_hook("Bash", "lead", r"\S", command="echo 'echo replaced' > hard.sh && " + self.command)
        link.unlink()
        self.register()
        with self.subTest(state="unlinked"):
            self.check_hook("Bash", "lead", command=self.command)

    def test_copy_with_parents_cannot_replace_registry(self):
        record = self.root / "spare/.herdr-tracks/tools.json"
        record.parent.mkdir(parents=True)
        record.write_text("{}\n")
        self.check_hook("Bash", "lead", r"\S", command="cd spare && cp --parents .herdr-tracks/tools.json ..")

    def test_release_download_cannot_overwrite_registered_tool(self):
        download = "GH_TOKEN=$(gh auth token --user example) gh release download v1 --clobber"
        commands = (download + " -D tools", "cd tools && " + download)
        for command in commands:
            with self.subTest(command=command, state="unregistered"):
                self.check_hook("Bash", "lead", command=command)
        self.register()
        for command in commands:
            with self.subTest(command=command, state="registered"):
                self.check_hook("Bash", "lead", r"\S", command=command)
        with self.subTest(target="spare"):
            self.check_hook("Bash", "lead", command=download + " -D spare")

    def test_registration_covers_only_the_original_location(self):
        other = self.root / "other"
        (other / "tools").mkdir(parents=True)
        (other / self.script).write_bytes((self.root / self.script).read_bytes())
        self.register()
        self.check_hook("Bash", "lead", command=self.command)
        self.check_hook("Bash", "lead", r"\S", command="cd other && " + self.command)
        (self.root / "tools").rename(self.root / "moved")
        (self.root / "tools").symlink_to(self.root / "moved", target_is_directory=True)
        self.check_hook("Bash", "lead", "連結|symlink", command=self.command)
