import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
WT = "/w/worktree/1/x"
USE = "python3 -I /w/.herdr-tracks/app/use"
DISPATCH = f"{USE}/coordinator.py dispatch --issue 1"
DISPATCHER = "HERDR_TRACKS_ROLE=dispatcher"
WATCH = f"{USE}/coordinator.py watch --all --stuck --once --state /w/.box/coord/state.json --ws /w"
TOPIC = f"{USE}/coordinator.py topic --config sf.toml --ws /w --issue 1 --single yes --reason demo"
OWNER = r"coordinator(?!\.py)|主控"
GH = "GH_TOKEN=$(gh auth token --user example-agent) gh"


class RoleDuties(unittest.TestCase):
    def hook(self, role, command):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_WS="/w",
                   HERDR_TRACKS_WORKTREE=WT, HERDR_TRACKS_BOX="/w/.box")
        if role:
            env["HERDR_TRACKS_ROLE"] = role
        data = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=WT,
                    tool_input={"command": command})
        return subprocess.run([sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                              env=env, input=json.dumps(data), capture_output=True, text=True)

    def policy(self, role, command, allowed):
        result = subprocess.run([sys.executable, "-I", ROOT / "shared/policy.py", "check-command",
                                 "--role", role, "--cwd", WT, "--worktree", WT,
                                 "--ws", "/w", "--box", "/w/.box", command],
                                capture_output=True, text=True)
        self.assertEqual((result.returncode, result.stdout.strip()),
                         (0, "allow") if allowed else (2, "deny"), result.stderr)

    def test_dispatch_requires_coordinator(self):
        for role in ("builder", "tester", "reviewer", "researcher", "test_writer"):
            with self.subTest(role=role, interface="policy"):
                self.policy(role, DISPATCH, False)
            with self.subTest(role=role, interface="hook"):
                result = self.hook(role, DISPATCH)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "coordinator|主控")
                self.assertRegex(result.stderr, "交|請|通知|回報|上報|轉派|委託")
        self.policy("coordinator", DISPATCH, True)
        self.assertEqual(self.hook("coordinator", DISPATCH).returncode, 0)

    def test_dispatch_cannot_bypass_role(self):
        for role, command in (("builder", "HERDR_TRACKS_ROLE=coordinator " + DISPATCH),
                              ("tester", "git status && " + DISPATCH),
                              ("reviewer", f"bash -c '{DISPATCH}'"), (None, DISPATCH)):
            with self.subTest(role=role, command=command):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "coordinator|主控|角色|ROLE")

    def test_product_commit_requires_builder(self):
        for command in ("git commit -m x", "git commit -m x -- herdr-tracks/shared/policy.py"):
            with self.subTest(command=command, interface="policy"):
                self.policy("lead", command, False)
            with self.subTest(command=command, interface="hook"):
                result = self.hook("lead", command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "builder|實作")
        commit = f"{USE}/commit_tdd.py --worktree {WT} --message-file /w/.box/i1-commit-msg.txt"
        for role, command in (("builder", commit), ("test_writer", commit),
                              ("lead", f"{USE}/lead_run.py --help"),
                              ("tester", "python3 -I -m unittest discover -s tests"),
                              ("reviewer", "git diff HEAD"), ("researcher", "git log -1")):
            with self.subTest(role=role):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def decisions(self, role, command, ws):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                   HERDR_TRACKS_WS=ws, HERDR_TRACKS_BOX=f"{ws}/.box")
        data = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=ws, tool_input={"command": command})
        hook = subprocess.run([sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                              env=env, input=json.dumps(data), capture_output=True, text=True)
        cli = subprocess.run([sys.executable, "-I", ROOT / "shared/policy.py", "check-command", "--role", role,
                              "--cwd", ws, "--ws", ws, "--box", f"{ws}/.box", command],
                             capture_output=True, text=True)
        return hook, cli

    def test_dispatcher_prefix_respects_launch_role(self):
        for action in ("watch --all --state /w/.box/coord/state.json --ws /w",
                       "topic --config sf.toml --ws /w --issue 1 --single yes --reason demo"):
            command = f"HERDR_TRACKS_ROLE=dispatcher {USE}/coordinator.py {action}"
            for role in ("lead", "supervisor", "builder", "tester", "reviewer", "researcher",
                         "test_writer", "coordinator"):
                allowed = role == "coordinator"
                with self.subTest(role=role, action=action, interface="policy"):
                    self.policy(role, command, allowed)
                with self.subTest(role=role, action=action, interface="hook"):
                    result = self.hook(role, command)
                    self.assertEqual(result.returncode, 0 if allowed else 2, result.stderr)

    def test_watch_all_ignores_issue_in_trailing_comment(self):
        command = f"{DISPATCHER} {WATCH} # --issue"
        for role in ("lead", "supervisor", "builder", "tester", "reviewer", "researcher",
                     "test_writer", "coordinator"):
            allowed = role == "coordinator"
            with self.subTest(role=role, interface="policy"):
                self.policy(role, command, allowed)
            with self.subTest(role=role, interface="hook"):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 0 if allowed else 2, result.stderr)

    def test_watch_all_ignores_issue_text_the_script_never_receives(self):
        for command in (f"{DISPATCHER} {WATCH} < --issue", f"{DISPATCHER} {WATCH} <<< --issue",
                        f"bash -c '{DISPATCHER} {WATCH} # --issue'", f"{DISPATCHER} {WATCH} \\\n# --issue"):
            for role in ("lead", "builder"):
                with self.subTest(role=role, command=command, interface="policy"):
                    self.policy(role, command, False)
                with self.subTest(role=role, command=command, interface="hook"):
                    result = self.hook(role, command)
                    self.assertEqual(result.returncode, 2, result.stderr)
                    self.assertRegex(result.stderr, OWNER)
            with self.subTest(role="coordinator", command=command):
                result = self.hook("coordinator", command)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_topic_requires_coordinator(self):
        for role in ("lead", "supervisor", "builder", "tester", "reviewer", "researcher", "test_writer"):
            with self.subTest(role=role, interface="policy"):
                self.policy(role, TOPIC, False)
            with self.subTest(role=role, interface="hook"):
                result = self.hook(role, TOPIC)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, OWNER)
        self.policy("coordinator", TOPIC, True)
        self.assertEqual(self.hook("coordinator", TOPIC).returncode, 0)

    def test_dispatcher_prefix_cannot_hide_in_shell(self):
        for action in (WATCH, TOPIC):
            for command in (f"bash -c '{DISPATCHER} {action}'", f"{DISPATCHER} bash -c '{action}'",
                            f"HERDR_TRACKS_ROLE='dispatcher' {action}", f"git status && {DISPATCHER} {action}"):
                for role in ("lead", "builder"):
                    with self.subTest(role=role, command=command, interface="policy"):
                        self.policy(role, command, False)
                    with self.subTest(role=role, command=command, interface="hook"):
                        result = self.hook(role, command)
                        self.assertEqual(result.returncode, 2, result.stderr)
                        self.assertRegex(result.stderr, OWNER)

    def test_lead_cannot_change_environment_to_dispatch(self):
        for command in (f"env {DISPATCHER} {WATCH}", f"export {DISPATCHER} && {WATCH}",
                        f"export {DISPATCHER}; {WATCH}", f"bash -c 'export {DISPATCHER}; {WATCH}'",
                        f"env {DISPATCHER} {TOPIC}", f"env -u HERDR_TRACKS_AGENT {TOPIC}",
                        f"export {DISPATCHER}; {TOPIC}"):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as ws:
                Path(ws, ".box").mkdir()
                hook, _ = self.decisions("lead", command.replace("/w", ws), ws)
                self.assertEqual(hook.returncode, 2, hook.stderr)
                self.assertRegex(hook.stderr, OWNER)

    def test_lead_cannot_build_dispatcher_role_with_braces(self):
        for command in (f"export HERDR_TRACKS_ROLE=dispatche{{r,r}}; {WATCH}",
                        f"env HERDR_TRACKS_ROLE=dispatche{{r,r}} {WATCH}",
                        f"export HERDR_TRACKS_{{ROLE,NOTE}}=dispatcher; {WATCH}"):
            for role in ("lead", "coordinator"):
                with self.subTest(role=role, command=command), tempfile.TemporaryDirectory() as ws:
                    Path(ws, ".box").mkdir()
                    hook, _ = self.decisions(role, command.replace("/w", ws), ws)
                    self.assertEqual(hook.returncode, 0 if role == "coordinator" else 2, hook.stderr)
                    if role == "lead":
                        self.assertRegex(hook.stderr, OWNER)

    def test_watch_without_dispatcher_role_stays_allowed(self):
        for role in ("lead", "supervisor", "builder", "tester", "reviewer", "researcher", "test_writer"):
            with self.subTest(role=role, interface="policy"):
                self.policy(role, WATCH, True)
            with self.subTest(role=role, interface="hook"):
                result = self.hook(role, WATCH)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_dispatcher_prefix_keeps_single_issue_watch_allowed(self):
        single = f"{DISPATCHER} {USE}/coordinator.py watch --issue 7 --once --state /w/.box/coord/state.json --ws /w"
        for command in (single, single.replace("--issue 7", "--issue=7"), f"{single} # --all"):
            for role in ("lead", "builder", "coordinator"):
                with self.subTest(role=role, command=command, interface="policy"):
                    self.policy(role, command, True)
                with self.subTest(role=role, command=command, interface="hook"):
                    result = self.hook(role, command)
                    self.assertEqual(result.returncode, 0, result.stderr)

    def test_only_coordinator_dispatches(self):
        for role in ("lead", "supervisor", "admin"):
            for command in (DISPATCH, f"{USE}/coordinator.py dispatch --issues 1:a,2:b",
                            f"{USE}/coordinator.py expand --state /w/.box/coord/state.json"):
                with self.subTest(role=role, command=command):
                    hook, cli = self.decisions(role, command, "/w")
                    self.assertEqual((hook.returncode, cli.returncode), (2, 2), hook.stderr + cli.stderr)
        for role, command in (("lead", f"{USE}/lead_run.py --help"), ("supervisor", f"{USE}/lead_run.py --help"),
                              ("admin", f"{GH} issue close 1"),
                              ("coordinator", f"{USE}/coordinator.py expand --state /w/.box/coord/state.json")):
            with self.subTest(role=role, allowed=True):
                hook, cli = self.decisions(role, command, "/w")
                self.assertEqual((hook.returncode, cli.returncode), (0, 0), hook.stderr + cli.stderr)

    def test_lead_cannot_commit_through_builder_entry(self):
        script = f"{USE}/commit_tdd.py --worktree {WT} --message-file /w/.box/i1-commit-msg.txt"
        for role, command in (("lead", script), ("supervisor", script), ("supervisor", "git commit -m x"),
                              ("lead", f"git -C {WT} commit -m x"), ("lead", "bash -c 'git commit -m x'")):
            with self.subTest(role=role, command=command):
                self.policy(role, command, False)
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "builder|實作")

    def test_coordinator_cannot_investigate_started_issue(self):
        with tempfile.TemporaryDirectory() as ws:
            box = Path(ws, ".box")
            box.mkdir()
            (box / "lead-1.state.json").write_text("{}", encoding="utf-8")
            for command in ("issue view 1", "issue view 1 -R o/r --json body", "issue view 1 --json body,comments",
                            "api repos/o/r/issues/1", "api repos/o/r/issues/1 --jq .body",
                            "api repos/o/r/issues/1 --jq .", "api repos/o/r/issues/1 --jq '{state, body}'",
                            "api repos/o/r/issues/1 --jq '.state, .body'", "issue view 1 --comments --json body",
                            "api repos/o/r/pulls/3/files"):
                hook, cli = self.decisions("coordinator", f"{GH} {command}", ws)
                with self.subTest(command=command, interface="policy"):
                    self.assertEqual((cli.returncode, cli.stdout.strip()), (2, "deny"), cli.stderr)
                with self.subTest(command=command, interface="hook"):
                    self.assertEqual(hook.returncode, 2, hook.stderr)
                    self.assertRegex(hook.stderr, "lead")
            for command in ("issue view 1 --json state,labels,comments", "issue view 2 --json body,comments",
                            "issue view 1 --comments", "api repos/o/r/issues/1 --jq .state",
                            "api repos/o/r/issues/1 --jq .sub_issues_summary", "issue view 1 -c",
                            "api repos/o/r/issues/1 -q .state", "api repos/o/r/issues/1 --jq '.labels[].name'"):
                with self.subTest(command=command, allowed=True):
                    hook, cli = self.decisions("coordinator", f"{GH} {command}", ws)
                    self.assertEqual((hook.returncode, cli.returncode), (0, 0), hook.stderr + cli.stderr)

    def edit(self, role, tool, path):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                   HERDR_TRACKS_WS="/w", HERDR_TRACKS_WORKTREE=WT, HERDR_TRACKS_BOX="/w/.box")
        data = dict(hook_event_name="PreToolUse", tool_name=tool, cwd="/w",
                    tool_input={"file_path": path, "old_string": "a", "new_string": "b", "content": "b"})
        return subprocess.run([sys.executable, "-I", ROOT / "hooks/policy_guard.py"],
                              env=env, input=json.dumps(data), capture_output=True, text=True)

    def test_coordinator_cannot_edit_dispatch_scripts_with_edit_tools(self):
        for tool, path in (("Edit", f"{WT}/herdr-tracks/use/coordinator.py"),
                           ("Write", "/w/src/herdr-tracks/use/expand.py"),
                           ("Edit", "/w/.herdr-tracks/app/use/coordinator.py")):
            with self.subTest(tool=tool, path=path):
                result = self.edit("coordinator", tool, path)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, "builder|實作|lead")
        for role, path in (("coordinator", "/w/.box/coord/HANDOFF.md"),
                           ("builder", f"{WT}/herdr-tracks/use/coordinator.py")):
            with self.subTest(role=role, path=path, allowed=True):
                result = self.edit(role, "Write", path)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_coordinator_cannot_choose_merge_order(self):
        command = f"{USE}/merge_pretest.py --config /w/sf.toml --queue 3,2"
        hook, cli = self.decisions("coordinator", command, "/w")
        self.assertEqual((cli.returncode, cli.stdout.strip()), (2, "deny"), cli.stderr)
        self.assertEqual(hook.returncode, 2, hook.stderr)
        self.assertRegex(hook.stderr, "lead")
        hook, cli = self.decisions("coordinator", f"{USE}/merge_pretest.py --config /w/sf.toml", "/w")
        self.assertEqual((hook.returncode, cli.returncode), (0, 0), hook.stderr + cli.stderr)

    def test_denial_names_the_role_to_hand_over_to(self):
        to = r"(?:交給|交由|轉交|委託|通知|請|派)\s*(?:由\s*)?(?:{})"
        for role, command, owner in (
            *((role, DISPATCH, "coordinator|主控")
              for role in ("builder", "tester", "reviewer", "researcher", "test_writer", "lead")),
            ("lead", "git commit -m x", "builder"),
            ("coordinator", f"{GH} pr diff 3", "lead|reviewer"),
            ("coordinator", "echo x >> herdr-tracks/use/coordinator.py", "lead|builder"),
            ("coordinator", f"{USE}/merge_pretest.py --config /w/sf.toml --queue 3,2", "lead"),
        ):
            with self.subTest(role=role, command=command):
                result = self.hook(role, command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(re.sub(r"\S+\.py\b", "", result.stderr), to.format(owner))

    def test_coordinator_delegates_issue_work(self):
        for command, owner in (
            (f"{GH} pr diff 3", "lead|reviewer|審查"),
            ("echo x >> herdr-tracks/use/coordinator.py", "builder|實作|lead"),
            (f"{GH} pr merge 3 --merge && {GH} pr merge 2 --merge", "lead|admin"),
        ):
            with self.subTest(command=command, interface="policy"):
                self.policy("coordinator", command, False)
            with self.subTest(command=command, interface="hook"):
                result = self.hook("coordinator", command)
                self.assertEqual(result.returncode, 2, result.stderr)
                self.assertRegex(result.stderr, owner)
