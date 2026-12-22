import json
import os
import re
import shlex
import subprocess
import sys
import unittest
from unittest import mock

from init_helpers import WsCase, init, snapshot

import init_contract
import ws_harness

NAME = "ws-harness"
SKILLS = ("tdd-workflow", "tdd-workflow-init")
CODEX_CFG = os.path.join(".codex", "config.toml")


def row(plan):
    return [i for i in plan["items"] if i["name"] == NAME][0]


def git(d, *a):
    return subprocess.run(["git", "-C", d, "-c", "user.name=t", "-c", "user.email=t@users.noreply.github.com", *a],
                          capture_output=True, text=True, check=True).stdout.strip()


def commands(path):
    with open(path, encoding="utf-8") as f:
        d = json.load(f)
    out = []

    def walk(x):
        if isinstance(x, dict):
            if x.get("type") == "command" and isinstance(x.get("command"), str):
                out.append(x["command"])
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(d)
    return out


class WsHarnessTest(WsCase):
    def setUp(self):
        super().setUp()
        self.src = os.path.join(self.ws, "src")
        os.makedirs(self.src)
        git(self.src, "init", "-q", "-b", "main")
        with open(os.path.join(self.src, "README.md"), "w") as f:
            f.write("x\n")
        git(self.src, "add", "README.md")
        git(self.src, "commit", "-q", "-m", "init")

    def go(self, **kw):
        return init.run(self.ws, home=self.home, only=[NAME], **kw)

    def p(self, *parts):
        return os.path.join(self.ws, *parts)

    def test_is_a_required_item(self):
        self.assertIn(NAME, init_contract.REQUIRED_ITEMS)
        self.assertIn(NAME, [i.name for i in init.items()])

    def test_dry_run_reports_missing_and_writes_nothing(self):
        before = snapshot(self.tmp)
        plan = self.go()
        self.assertEqual(row(plan)["state"], "missing")
        self.assertEqual(snapshot(self.tmp), before)

    def test_apply_without_consent_raises_and_writes_nothing(self):
        before = snapshot(self.tmp)
        for c in (None, False, "y"):
            with self.assertRaises(init.ConsentRequired):
                self.go(dry_run=False, consent=c)
        self.assertEqual(snapshot(self.tmp), before)

    def test_apply_installs_the_harness_at_ws(self):
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done", row(plan)["detail"])
        self.assertTrue(os.path.isfile(self.p("AGENTS.md")))
        self.assertTrue(os.path.islink(self.p("CLAUDE.md")))
        self.assertEqual(os.readlink(self.p("CLAUDE.md")), "AGENTS.md")
        self.assertTrue(os.path.islink(self.p(".claude", "skills")))
        self.assertEqual(os.readlink(self.p(".claude", "skills")), os.path.join("..", ".agents", "skills"))
        for n in SKILLS:
            d = self.p(".agents", "skills", n)
            self.assertFalse(os.path.islink(d))
            self.assertTrue(os.path.isfile(os.path.join(d, "SKILL.md")))
        for rel in ((".claude", "settings.json"), (".codex", "hooks.json"), (".agents", "hooks.json")):
            self.assertTrue(os.path.isfile(self.p(*rel)), rel)
        self.assertTrue(os.path.isfile(self.p(".herdr-tracks", "app", "hooks", "gh_explicit_account.py")))

    def test_claude_registers_coordinator_watch_for_bash_and_monitor(self):
        self.go(dry_run=False, consent=True)
        with open(self.p(".claude", "settings.json"), encoding="utf-8") as f:
            groups = json.load(f)["hooks"]["PreToolUse"]
        script = self.p(".herdr-tracks", "app", "hooks", "coordinator_watch.py")
        self.assertTrue(os.path.isfile(script))
        for tool in ("Bash", "Monitor"):
            with self.subTest(tool=tool):
                self.assertTrue(any(
                    script in shlex.split(hook["command"])
                    for group in groups if re.fullmatch(group["matcher"], tool)
                    for hook in group["hooks"] if hook["type"] == "command"
                ))

    def test_default_hooks_require_consent_to_create_space_even_without_pane_marker(self):
        self.go(dry_run=False, consent=True)
        command = "herdr workspace create --label demo"
        bash = {"tool_name": "Bash", "tool_input": {"command": command}}
        agy = {"toolCall": {"name": "run_command", "args": {"CommandLine": command}}}
        for path, key, tool, event in (
            (".claude/settings.json", "hooks", "Bash", bash),
            (".codex/hooks.json", "hooks", "Bash", bash),
            (".agents/hooks.json", "herdr-tracks", "run_command", agy),
        ):
            with open(self.p(path), encoding="utf-8") as f:
                groups = json.load(f)[key]["PreToolUse"]
            for marked in (False, True):
                with self.subTest(path=path, marked=marked):
                    env = dict(os.environ)
                    env.pop("HERDR_TRACKS_AGENT", None)
                    env.pop("HERDR_TRACKS_ISSUE", None)
                    if marked:
                        env["HERDR_TRACKS_AGENT"] = "1"
                    reasons = []
                    for group in groups:
                        if group["matcher"] != tool:
                            continue
                        for hook in group["hooks"]:
                            result = subprocess.run(shlex.split(hook["command"]), cwd=self.ws, env=env,
                                                    input=json.dumps(event), text=True, capture_output=True)
                            if tool == "Bash":
                                self.assertIn(result.returncode, (0, 2), result.stderr)
                                if result.returncode == 2:
                                    reasons.append(result.stderr)
                            else:
                                self.assertEqual(result.returncode, 0, result.stderr)
                                reply = json.loads(result.stdout or "{}")
                                if reply.get("decision") == "deny":
                                    reasons.append(reply["reason"])
                    self.assertTrue(reasons, "workspace create was allowed")
                    self.assertRegex("\n".join(reasons), r"(?i)space.*(使用者同意|user consent)")

    def test_default_hooks_deny_wrapped_space_creation_but_allow_listing(self):
        self.go(dry_run=False, consent=True)
        creations = (
            """herdr 'workspace' "create" --label demo""",
            "bash -c 'herdr workspace create --label demo'",
            "herdr --machine m workspace create --label demo",
            "printf 'y\\n' | herdr workspace create --label demo",
            "printf 'y\\n' | script -qec 'herdr workspace create --label demo' /dev/null",
            "printf 'y\\n' | script -qec'herdr workspace create --label demo' /dev/null",
            "herdr --session s workspace create",
            "script --comm 'herdr workspace create --label demo' /dev/null",
            r"herdr workspace create --label $'it\'s'",
            "echo 'herdr workspace create' | bash",
            "bash <<<'herdr workspace create'",
            "ksh -c 'herdr workspace create'",
            "setsid herdr workspace create",
            'setsid herdr workspace "create"',
            r"setsid herdr workspace c\reate",
            "flock /tmp/demo.lock herdr workspace create",
            "watch herdr workspace create",
            "env -i herdr workspace create",
            "# don't\nherdr workspace create",
            "herdr workspace \\\ncreate",
            "bash <<'EOF'\nherdr workspace create\nEOF",
            "HeRdR WoRkSpAcE CrEaTe",
            "herdr   workspace   create",
            "herdr\tworkspace\tcreate",
        )
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", "HERDR_TRACKS_ISSUE")}
        for path, key, tool in (
            (".claude/settings.json", "hooks", "Bash"),
            (".codex/hooks.json", "hooks", "Bash"),
            (".agents/hooks.json", "herdr-tracks", "run_command"),
        ):
            with open(self.p(path), encoding="utf-8") as f:
                groups = json.load(f)[key]["PreToolUse"]
            hooks = [hook["command"] for group in groups if group["matcher"] == tool for hook in group["hooks"]]
            for marked in (False, True):
                for command in ("herdr workspace list", *creations):
                    with self.subTest(path=path, marked=marked, command=command):
                        if tool == "Bash":
                            event = {"tool_name": tool, "tool_input": {"command": command}}
                        else:
                            event = {"toolCall": {"name": tool, "args": {"CommandLine": command}}}
                        reasons = []
                        for hook in hooks:
                            result = subprocess.run(
                                shlex.split(hook), cwd=self.ws, input=json.dumps(event), text=True,
                                env=dict(env, HERDR_TRACKS_AGENT="1") if marked else env, capture_output=True)
                            if tool == "Bash":
                                self.assertIn(result.returncode, (0, 2), result.stderr)
                                if result.returncode == 2:
                                    reasons.append(result.stderr)
                            else:
                                self.assertEqual(result.returncode, 0, result.stderr)
                                reply = json.loads(result.stdout or "{}")
                                if reply.get("decision") == "deny":
                                    reasons.append(reply["reason"])
                        if command == "herdr workspace list":
                            self.assertEqual(reasons, [])
                        else:
                            self.assertTrue(reasons, "workspace create was allowed")
                            self.assertRegex("\n".join(reasons), r"(?i)space.*(使用者同意|user consent)")

    def assert_default_hooks_deny_space_creation(self, *commands_to_deny):
        self.go(dry_run=False, consent=True)
        env = {k: v for k, v in os.environ.items() if k not in ("HERDR_TRACKS_AGENT", "HERDR_TRACKS_ISSUE")}
        for path, key, tool in (
            (".claude/settings.json", "hooks", "Bash"),
            (".codex/hooks.json", "hooks", "Bash"),
            (".agents/hooks.json", "herdr-tracks", "run_command"),
        ):
            with open(self.p(path), encoding="utf-8") as f:
                groups = json.load(f)[key]["PreToolUse"]
            hooks = [hook["command"] for group in groups if group["matcher"] == tool for hook in group["hooks"]]
            for marked in (False, True):
                for command in commands_to_deny:
                    with self.subTest(path=path, marked=marked, command=command):
                        if tool == "Bash":
                            event = {"tool_name": tool, "tool_input": {"command": command}}
                        else:
                            event = {"toolCall": {"name": tool, "args": {"CommandLine": command}}}
                        reasons = []
                        for hook in hooks:
                            result = subprocess.run(
                                shlex.split(hook), cwd=self.ws, input=json.dumps(event), text=True,
                                env=dict(env, HERDR_TRACKS_AGENT="1") if marked else env, capture_output=True)
                            if tool == "Bash":
                                self.assertIn(result.returncode, (0, 2), result.stderr)
                                if result.returncode == 2:
                                    reasons.append(result.stderr)
                            else:
                                self.assertEqual(result.returncode, 0, result.stderr)
                                reply = json.loads(result.stdout or "{}")
                                if reply.get("decision") == "deny":
                                    reasons.append(reply["reason"])
                        self.assertTrue(reasons, "workspace create was allowed")
                        self.assertRegex("\n".join(reasons), r"(?i)space.*(使用者同意|user consent)")

    def test_default_hooks_deny_space_creation_split_inside_a_word_by_line_continuation(self):
        self.assert_default_hooks_deny_space_creation(
            "herdr workspace cre\\\nate",
            "herdr work\\\nspace create",
        )

    def test_default_hooks_deny_space_creation_when_herdr_is_not_the_literal_command_word(self):
        self.assert_default_hooks_deny_space_creation(
            '"$HERDR_BIN_PATH" workspace create',
            "H=herdr; $H workspace create",
        )

    def test_default_hooks_deny_wrapped_space_creation_with_single_quoted_word(self):
        self.assert_default_hooks_deny_space_creation(
            "setsid herdr workspace 'create'",
        )

    def test_default_hooks_deny_wrapped_space_creation_with_quoting_outside_the_create_word(self):
        self.assert_default_hooks_deny_space_creation(
            "setsid herdr 'workspace' create",
            r"setsid herdr work\space create",
            r"setsid h\erdr workspace create",
        )

    def test_init_never_writes_the_target_repo(self):
        before = snapshot(self.src)
        branches = git(self.src, "branch", "--format=%(refname:short)")
        worktrees = git(self.src, "worktree", "list", "--porcelain")
        init.run(self.ws, home=self.home, dry_run=False, consent=True)
        self.assertEqual(snapshot(self.src), before)
        self.assertEqual(git(self.src, "branch", "--format=%(refname:short)"), branches)
        self.assertEqual(git(self.src, "worktree", "list", "--porcelain"), worktrees)

    def test_hook_commands_are_absolute_paths_into_the_app_and_never_use_project_dir(self):
        self.go(dry_run=False, consent=True)
        app = self.p(".herdr-tracks", "app")
        for rel in ((".claude", "settings.json"), (".codex", "hooks.json"), (".agents", "hooks.json")):
            cmds = commands(self.p(*rel))
            self.assertTrue(cmds, rel)
            for c in cmds:
                self.assertNotIn("CLAUDE_PROJECT_DIR", c)
                self.assertIn(app + os.sep, c)

    def test_codex_and_claude_hooks_match_bash_and_agy_uses_its_own_shape(self):
        self.go(dry_run=False, consent=True)
        for rel in ((".claude", "settings.json"), (".codex", "hooks.json")):
            with open(self.p(*rel), encoding="utf-8") as f:
                d = json.load(f)
            self.assertEqual(d["hooks"]["PreToolUse"][0]["matcher"], "Bash")
        with open(self.p(".agents", "hooks.json"), encoding="utf-8") as f:
            d = json.load(f)
        self.assertNotIn("hooks", d)
        entry = list(d.values())[0]["PreToolUse"][0]
        self.assertEqual(entry["matcher"], "run_command")

    def test_copied_hook_runs_from_the_app(self):
        self.go(dry_run=False, consent=True)
        cmd = commands(self.p(".claude", "settings.json"))[0]
        env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}
        env["HERDR_TRACKS_AGENT"] = "1"
        deny = subprocess.run(cmd, shell=True, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "gh pr list"}}),
                              capture_output=True, text=True, env=env, cwd=self.tmp)
        self.assertEqual(deny.returncode, 2, deny.stderr)
        allow = subprocess.run(cmd, shell=True, input=json.dumps({"tool_name": "Bash", "tool_input": {"command": "ls"}}),
                               capture_output=True, text=True, env=env, cwd=self.tmp)
        self.assertEqual(allow.returncode, 0, allow.stderr)

    def test_copied_guards_import_their_dependencies_from_the_app(self):
        self.go(dry_run=False, consent=True)
        for hook in ("edit_scope_guard.py", "policy_guard.py"):
            path = self.p(".herdr-tracks", "app", "hooks", hook)
            r = subprocess.run([sys.executable, "-I", path], input="{}", capture_output=True, text=True, cwd=self.tmp)
            self.assertNotIn("ModuleNotFoundError", r.stderr, hook)
            self.assertNotIn("FileNotFoundError", r.stderr, hook)

    def test_second_run_changes_nothing(self):
        self.go(dry_run=False, consent=True)
        snap = snapshot(self.tmp)
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(snapshot(self.tmp), snap)
        self.assertEqual((row(plan)["state"], row(plan)["action"]), ("done", "skip"))

    def test_existing_different_user_file_is_a_conflict_and_is_not_overwritten(self):
        os.makedirs(self.p(".claude"))
        with open(self.p(".claude", "settings.json"), "w", encoding="utf-8") as f:
            f.write("{}\n")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "conflict")
        self.assertIn(os.path.join(".claude", "settings.json"), row(plan)["detail"])
        with open(self.p(".claude", "settings.json"), encoding="utf-8") as f:
            self.assertEqual(f.read(), "{}\n")

    def test_outdated_app_file_is_refreshed(self):
        self.go(dry_run=False, consent=True)
        hook = self.p(".herdr-tracks", "app", "hooks", "gh_explicit_account.py")
        with open(hook, "w", encoding="utf-8") as f:
            f.write("old\n")
        self.assertEqual(row(self.go())["state"], "missing")
        plan = self.go(dry_run=False, consent=True)
        self.assertEqual(row(plan)["state"], "done")
        with open(hook, encoding="utf-8") as f:
            self.assertNotEqual(f.read(), "old\n")

    def test_switching_the_skill_install_to_a_link_is_one_setting(self):
        with mock.patch.object(ws_harness, "SKILL_INSTALL", "link"):
            plan = self.go(dry_run=False, consent=True)
            self.assertEqual(row(plan)["state"], "done", row(plan)["detail"])
        for n in SKILLS:
            d = self.p(".agents", "skills", n)
            self.assertTrue(os.path.islink(d))
            self.assertEqual(os.path.realpath(d), os.path.realpath(os.path.join(ws_harness.SKILLS_SRC, n)))

    def test_codex_hook_trust_is_only_guided_and_never_written(self):
        plan = self.go(dry_run=False, consent=True)
        detail = row(plan)["detail"]
        self.assertIn("project_root_markers", detail)
        self.assertIn("Trust all", detail)
        cfg = os.path.join(self.home, CODEX_CFG)
        if os.path.exists(cfg):
            with open(cfg, encoding="utf-8") as f:
                self.assertNotIn("hooks.state", f.read())

    def test_codex_hook_trust_hint_disappears_once_the_user_trusted_it(self):
        self.go(dry_run=False, consent=True)
        os.makedirs(os.path.join(self.home, ".codex"), exist_ok=True)
        with open(os.path.join(self.home, CODEX_CFG), "w", encoding="utf-8") as f:
            for key in ws_harness.codex_hook_keys(self.ws):
                f.write(f'[hooks.state."{key}"]\ntrusted_hash = "sha256:x"\n')
        self.assertNotIn("Trust all", row(self.go())["detail"])


if __name__ == "__main__":
    unittest.main()
