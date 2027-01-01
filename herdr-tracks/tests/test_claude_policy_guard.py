import json
import os
from pathlib import Path
import shlex
import subprocess
import sys

from init_helpers import WsCase, init


class ClaudePolicyGuardTest(WsCase):
    def setUp(self):
        super().setUp()
        init.run(self.ws, home=self.home, only=["ws-harness"], dry_run=False, consent=True)
        self.app = Path(self.ws).resolve() / ".herdr-tracks/app"
        self.guard = self.app / "hooks/policy_guard.py"

    def test_init_registers_bash_policy(self):
        settings = json.loads(Path(self.ws, ".claude/settings.json").read_text(encoding="utf-8"))
        scripts = [
            shlex.split(hook["command"])[2]
            for group in settings["hooks"]["PreToolUse"]
            if "Bash" in group["matcher"].split("|")
            for hook in group["hooks"] if hook["type"] == "command"
        ]
        self.assertIn(str(self.guard), scripts)

    def check_command(self, role, command, agent=True, *, issue=None, name=None):
        env = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        if agent:
            env["HERDR_TRACKS_AGENT"] = "1"
        if role is not None:
            env["HERDR_TRACKS_ROLE"] = role
        if issue:
            env["HERDR_TRACKS_ISSUE"] = issue
        if name:
            env["HERDR_TRACKS_AGENT_NAME"] = name
        data = {"tool_name": "Bash", "hook_event_name": "PreToolUse",
                "cwd": self.ws, "tool_input": {"command": command}}
        return subprocess.run([sys.executable, "-I", self.guard], cwd=self.ws, env=env,
                              input=json.dumps(data), text=True, capture_output=True, timeout=10)

    def test_issue_without_role_identifies_lead(self):
        send = (f"python3 -I {self.app}/use/session_message.py --config sf.toml --issue 1 "
                "--type question --to i2-claude-lead --text demo")
        result = self.check_command(None, send, issue="1")
        self.assertEqual(result.returncode, 0, result.stderr)
        close = "GH_TOKEN=$(gh auth token --user example) gh issue close 1"
        result = self.check_command(None, close, issue="1")
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertIn("lead_run.py", result.stderr)

    def test_named_worker_without_role_skips_management_policy(self):
        close = "GH_TOKEN=$(gh auth token --user example) gh issue close 1"
        result = self.check_command(None, close, issue="1", name="i1-builder")
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_blank_role_is_treated_as_missing(self):
        send = (f"python3 -I {self.app}/use/session_message.py --config sf.toml --issue 1 "
                "--type question --to i2-claude-lead --text demo")
        forbidden = (
            ("git push --force origin fix/1-x", "強制|force"),
            ("herdr pane send-keys p1 Enter", "approvals.py"),
            ("git -C src reset --hard", "reset|src|工作樹"),
            ("GH_TOKEN=$(gh auth token --user example) gh issue close 1", "lead_run.py"),
        )
        for issue, agent in ((None, False), (None, True), ("1", False), ("1", True)):
            for command, reason in forbidden:
                with self.subTest(issue=issue, agent=agent, command=command):
                    result = self.check_command("", command, agent, issue=issue)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, reason)
            with self.subTest(issue=issue, agent=agent, command="session_message.py"):
                result = self.check_command("", send, agent, issue=issue)
                self.assertEqual(result.returncode, 0 if issue else 2, result.stderr)
                if not issue:
                    self.assertRegex(result.stderr, "coordinator.*verify")

    def test_forbidden_commands_by_launch_role(self):
        close = "GH_TOKEN=$(gh auth token --user example) gh issue close 1"
        for role, agent in (("lead", True), ("admin", True), ("coordinator", True),
                            (None, True), (None, False)):
            cases = [
                ("git push --force origin fix/1-x", "強制|force"),
                ("herdr pane send-keys p1 Enter", "approvals.py"),
                ("git -C src reset --hard", "reset|src|工作樹"),
                ("git status && LANG=C herdr pane send-keys p1 Enter", "approvals.py"),
            ]
            if role != "admin":
                cases.append((close, "lead_run.py"))
            for command, reason in cases:
                with self.subTest(role=role, agent=agent, command=command):
                    result = self.check_command(role, command, agent)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, reason)

    def test_wrappers_preserve_management_restrictions(self):
        for wrapper in ("env -u LANG", "env -i", "setsid"):
            for role in ("lead", "coordinator", "admin"):
                with self.subTest(wrapper=wrapper, role=role, action="reset"):
                    result = self.check_command(role, f"{wrapper} git -C src reset --hard")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, "reset|src|工作樹")
                with self.subTest(wrapper=wrapper, role=role, action="close"):
                    command = f"GH_TOKEN=$(gh auth token --user example) {wrapper} gh issue close 1"
                    result = self.check_command(role, command)
                    self.assertEqual(result.returncode, 0 if role == "admin" else 2, result.stderr)
                    if role != "admin":
                        self.assertIn("lead_run.py", result.stderr)

    def test_uncovered_commands_are_allowed(self):
        for role in ("lead", "coordinator", "admin"):
            with self.subTest(role=role):
                result = self.check_command(role, "demo-report --summary")
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_main_session_follows_coordinator_rules(self):
        send = (f"python3 -I {self.app}/use/session_message.py --config sf.toml --issue 1 "
                "--type question --to i2-claude-lead --text demo")
        for role, agent, code in (("lead", True, 0), ("coordinator", True, 2), (None, False, 2)):
            with self.subTest(role=role):
                result = self.check_command(role, send, agent)
                self.assertEqual(result.returncode, code, result.stderr)
                if code:
                    self.assertRegex(result.stderr, "coordinator.*verify")

    def test_uncovered_commands_are_recorded_in_box(self):
        box = Path(self.ws, ".box")
        for role, agent in (("lead", True), ("coordinator", True), ("admin", True), (None, False)):
            for program in ("demo-report", "docker image inspect"):
                command = f"{program} demo-{role or 'main'}"
                with self.subTest(role=role, command=command):
                    result = self.check_command(role, command, agent)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    records = [path.read_text(encoding="utf-8") for path in box.rglob("*") if path.is_file()]
                    self.assertTrue(any(command in text for text in records), records)

    def test_box_copy_is_not_a_fixed_entry(self):
        watch = "watch --all --stuck --state .box/coord/state.json --ws ."
        for role, agent in (("lead", True), ("coordinator", True), (None, False)):
            for root, code in ((self.app, 0), (Path(self.ws, ".box/herdr-tracks"), 2)):
                with self.subTest(role=role, root=root.name):
                    result = self.check_command(role, f"python3 -I {root}/use/coordinator.py {watch}", agent)
                    self.assertEqual(result.returncode, code, result.stderr)
                    if code:
                        self.assertIn(".box", result.stderr)

    def test_installed_hook_uses_session_role_for_duties(self):
        dispatch = (f"python3 -I {self.app}/use/coordinator.py dispatch --config sf.toml "
                    "--issues 1:demo --ws . --cwd src --state .box/coord/state.json")
        queue = f"python3 -I {self.app}/use/merge_pretest.py --config {self.ws}/sf.toml --queue 3,2"
        for role in (None, ""):
            with self.subTest(role=role, action="dispatch"):
                result = self.check_command(role, dispatch)
                self.assertEqual(result.returncode, 0, result.stderr)
            with self.subTest(role=role, action="queue"):
                result = self.check_command(role, queue, agent=False)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertIn("lead", result.stderr)
        for role in ("lead", "builder", "tester", "reviewer"):
            for prefix in ("", "env -u HERDR_TRACKS_ROLE ", "HERDR_TRACKS_ROLE=coordinator "):
                with self.subTest(role=role, prefix=prefix):
                    result = self.check_command(role, prefix + dispatch)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, "coordinator|主控")

    def test_dispatch_subagent_of_main_session_is_allowed(self):
        prefix = f"HERDR_TRACKS_ROLE=dispatcher python3 -I {self.app}/use/coordinator.py"
        for action in ("watch --all --stuck --once --state .box/coord/state.json --ws .",
                       "topic --config sf.toml --ws . --issue 1 --single yes --reason demo",
                       "dispatch --config sf.toml --issues 1:demo --ws . --cwd src --state .box/coord/state.json"):
            with self.subTest(action=action):
                result = self.check_command(None, f"{prefix} {action}", agent=False)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_role_never_grants_dispatch_to_others(self):
        dispatch = (f"python3 -I {self.app}/use/coordinator.py dispatch --config sf.toml "
                    "--issues 1:demo --ws . --cwd src --state .box/coord/state.json")
        missing = "(?:缺少|沒有|未設定|未提供)"
        subject = "(?:角色|HERDR_TRACKS_ROLE)"
        for role in (None, ""):
            for prefix in ("", "env -u HERDR_TRACKS_ISSUE ", "HERDR_TRACKS_ROLE=coordinator "):
                with self.subTest(role=role, prefix=prefix, session="lead"):
                    result = self.check_command(role, prefix + dispatch, issue="1")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, "coordinator|主控")
            for prefix in ("", "env -u HERDR_TRACKS_AGENT_NAME ", "HERDR_TRACKS_ROLE=coordinator "):
                with self.subTest(role=role, prefix=prefix, session="unknown"):
                    result = self.check_command(role, prefix + dispatch, issue="1", name="i1-builder")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, f"{missing}[^。]{{0,20}}{subject}|{subject}[^。]{{0,20}}{missing}")

    def test_missing_role_never_grants_dispatcher_actions_to_others(self):
        script = f"python3 -I {self.app}/use/coordinator.py"
        prefix = f"HERDR_TRACKS_ROLE=dispatcher {script}"
        watch = "watch --all --stuck --once --state .box/coord/state.json --ws ."
        topic = "topic --config sf.toml --ws . --issue 1 --single yes --reason demo"
        missing = "(?:缺少|沒有|未設定|未提供)"
        subject = "(?:角色|HERDR_TRACKS_ROLE)"
        for role in (None, ""):
            for command in (f"{prefix} {watch}", f"{prefix} {topic}", f"{script} {topic}"):
                with self.subTest(role=role, command=command, session="lead"):
                    result = self.check_command(role, command, issue="1")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, r"coordinator(?!\.py)|主控")
                with self.subTest(role=role, command=command, session="unknown"):
                    result = self.check_command(role, command, issue="1", name="i1-builder")
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, f"{missing}[^。]{{0,20}}{subject}|{subject}[^。]{{0,20}}{missing}")

    def test_inferred_coordinator_cannot_edit_dispatch_script(self):
        script = f"{self.ws}/src/herdr-tracks/use/coordinator.py"
        handoff = f"{self.ws}/.box/coord/HANDOFF.md"
        base = {k: v for k, v in os.environ.items() if not k.startswith("HERDR_TRACKS_")}
        for extra in ({}, {"HERDR_TRACKS_ROLE": ""}):
            for agent in ({}, {"HERDR_TRACKS_AGENT": "1"}):
                for session, path, code in (({}, script, 2), ({}, handoff, 0),
                                            ({"HERDR_TRACKS_ISSUE": "1"}, script, 0)):
                    with self.subTest(extra=extra, agent=agent, session=session, path=path):
                        data = {"tool_name": "Write", "hook_event_name": "PreToolUse", "cwd": self.ws,
                                "tool_input": {"file_path": path, "content": "demo"}}
                        result = subprocess.run(
                            [sys.executable, "-I", self.guard], cwd=self.ws, env={**base, **extra, **agent, **session},
                            input=json.dumps(data), text=True, capture_output=True, timeout=10)
                        self.assertEqual(result.returncode, code, result.stderr)
                        if code:
                            self.assertRegex(result.stderr, "builder|lead")

    def test_daily_coordinator_commands(self):
        ws = self.ws
        coordinator = f"python3 -I {self.app}/use/coordinator.py"
        for command in (
            f"{coordinator} dispatch --config sf.toml --issues 1:demo --ws . --cwd src --state .box/coord/state.json",
            f"{coordinator} watch --all --stuck --state .box/coord/state.json --ws .",
            f"{coordinator} decide --config sf.toml --issue 1 --kind return --basis AGENTS.md 補測試",
            f"python3 -I {ws}/src/herdr-tracks/init/init.py --ws {ws}",
            "git -C src status --short",
            "GH_TOKEN=$(gh auth token --user example) gh issue list",
        ):
            for role in ("coordinator", None):
                with self.subTest(role=role, command=command):
                    result = self.check_command(role, command, agent=role is not None)
                    self.assertEqual(result.returncode, 0, result.stderr)
