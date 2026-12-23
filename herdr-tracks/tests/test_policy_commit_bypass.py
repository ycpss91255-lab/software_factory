import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

from unittest.mock import patch

import _paths
import test_lead_run as tasks

GUARD = Path(__file__).resolve().parents[1] / "hooks/policy_guard.py"


class CommitBypassTest(unittest.TestCase):
    def setUp(self):
        self.ws = Path(_paths.tmpdir()).resolve()
        self.wt = self.ws / "worktree/7/demo"
        self.other = self.ws / "worktree/8/other"
        self.common = self.ws / "src/.git"
        self.box = self.ws / ".box"
        for path in (self.wt / "tests", self.other, self.box, self.common / "hooks",
                     self.common / "worktrees/demo", self.common / "worktrees/other"):
            path.mkdir(parents=True)

    def guard(self, role, command, cwd=None):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                   HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                   HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_BOX=str(self.box), HERDR_TRACKS_REPO="o/r")
        payload = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(cwd or self.wt),
                       tool_input={"command": command})
        return subprocess.run([sys.executable, "-I", str(GUARD)], input=json.dumps(payload), text=True,
                              capture_output=True, cwd=cwd or self.wt, env=env)

    def assert_denied(self, *commands):
        for role in ("builder", "test_writer"):
            for command in commands:
                with self.subTest(role=role, command=command):
                    result = self.guard(role, command)
                    self.assertEqual(result.returncode, 2, result.stdout)
                    self.assertTrue(result.stderr.strip())

    def test_merge_base_only_allows_the_assigned_worktree(self):
        script = self.ws / ".herdr-tracks/app/use/merge_base.py"
        for target, expected in ((self.wt, 0), (self.other, 2)):
            command = f"python3 -I {script} --worktree {target}"
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if expected == 0:
                    output = json.loads(result.stdout)["hookSpecificOutput"]
                    self.assertEqual(output["permissionDecision"], "allow")
                else:
                    self.assertTrue(result.stderr.strip())

    def test_merge_base_is_judged_by_the_worktree_its_arguments_select(self):
        script = f"python3 -I {self.ws}/.herdr-tracks/app/use/merge_base.py"
        cases = {
            f"{script} --worktree={self.wt}": 0,
            f"{script} --worktree={self.other}": 2,
            f"{script} --worktree {self.wt} --worktree {self.other}": 2,
            f"{script} --worktree {self.wt}/../../8/other": 2,
        }
        for command, expected in cases.items():
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command)
                self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                if expected:
                    self.assertTrue(result.stderr.strip())

    def test_only_fixed_commit_commands_are_accepted(self):
        runner, _, _ = tasks.make(str(self.ws), ws=str(self.ws), box=str(self.box))
        with patch.object(tasks.lead_run, "HERE", str(self.ws / ".herdr-tracks/app/use")):
            lines = runner.build_task().splitlines()
        commit, merge = (
            next(line.rsplit("：", 1)[1] for line in lines if f"/{script}.py --worktree " in line)
            for script in ("commit_tdd", "merge_base")
        )
        add = next(line for line in lines if "git add <paths>" in line)
        add = add.split("先 ", 1)[1].split("，", 1)[0].replace("<paths>", "tests/test_demo.py")
        cases = {
            add: 0, commit: 0, merge: 0,
            f"git -C {self.wt} add tests/test_demo.py": 0,
            f"{add} && {commit} && {merge}": 0,
            'git add "$file"': 2,
            f"{merge} $'--worktree' {self.other}": 2,
            f'{commit} ""{{--worktree,{self.other}}}': 2,
            "git add tests/*.py": 2,
            "git add $(pwd)": 2,
            f"{merge} \\\n--worktree {self.other}": 2,
            f"LANG=C {add}": 2,
            f"{add} > log": 2,
            f"bash -c '{commit}'": 2,
            f"sh -c '{merge}'": 2,
            f"true && {add}": 2,
            f"{add} ; {commit}": 2,
            f"{merge} --worktree {self.wt}": 2,
        }
        for command, code in cases.items():
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                if code:
                    self.assertRegex(result.stderr, r"git add\s+\S|--worktree\s+\S")
                else:
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")
        entries = (self.box / "approvals-7.jsonl").read_text().splitlines()
        self.assertNotIn("escalate", [json.loads(line)["action"] for line in entries])

    def test_commits_outside_the_checked_script_are_denied(self):
        script = self.ws / ".herdr-tracks/app/use/commit_tdd.py"
        message = self.box / "i7-commit-msg.txt"
        self.assert_denied(
            f"git -C {self.wt} commit -m skip",
            "sh -c 'git commit -m skip'",
            "env git commit -m skip",
            "git add tests/test_demo.py && git commit -m skip",
            "git commit-tree HEAD -m skip",
            "git update-ref refs/heads/feat/7-demo HEAD",
            f"python3 -I {script} --worktree {self.wt} --message-file {message} --no-verify",
        )

    def test_git_options_that_change_config_or_repository_are_denied(self):
        self.assert_denied(
            "git -c core.hooksPath=empty add tests/test_demo.py",
            "git -c core.fsmonitor=./run status",
            "git config core.hooksPath empty",
            f"git --git-dir={self.common}/worktrees/other add tests/test_demo.py",
            f"git -C {self.other} add tests/test_demo.py",
        )

    def test_writes_into_git_directories_are_denied(self):
        self.assert_denied(
            f"echo run > {self.common}/hooks/pre-commit",
            f"cp tests/test_demo.py {self.common}/hooks/pre-commit",
            f"touch {self.common}/config",
            f"touch {self.common}/worktrees/demo/config.worktree",
            f"touch {self.common}/worktrees/demo/commondir",
            f"touch {self.common}/worktrees/other/index",
        )

    def test_cd_sets_the_directory_for_commit_commands(self):
        add = "git add tests/test_demo.py"
        merge = f"python3 -I {self.ws}/.herdr-tracks/app/use/merge_base.py --worktree ."
        cases = (
            (self.wt, f"cd {self.ws}/src && {add}", 2),
            (self.ws, f"cd {self.wt} && {add}", 0),
            (self.ws, f"cd {self.wt} && {merge}", 0),
        )
        for cwd, command, code in cases:
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command, cwd)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                if code:
                    self.assertTrue(result.stderr.strip())
                else:
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_cd_and_git_directory_must_both_be_the_assigned_worktree(self):
        add = "add tests/test_demo.py"
        merge = f"python3 -I {self.ws}/.herdr-tracks/app/use/merge_base.py"
        cases = (
            (self.ws, f"git -C {self.wt} {add}", 0),
            (self.ws, f"git {add}", 2),
            (self.wt, f"cd {self.wt} && git -C ../../8/other {add}", 2),
            (self.wt, f"cd {self.ws}/src && {merge} --worktree {self.wt}", 2),
            (self.wt, f"cd {self.wt} && cd {self.ws}/src && git {add}", 2),
            (self.wt, f"cd {self.ws}/src && {merge} --worktree .", 2),
            (self.wt, merge, 2),
        )
        for cwd, command, code in cases:
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command, cwd)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                if code == 0:
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_commit_commands_cannot_be_combined_with_other_commands(self):
        add = "git add tests/test_demo.py"
        merge = f"python3 -I {self.ws}/.herdr-tracks/app/use/merge_base.py --worktree {self.wt}"
        cases = {
            f"{add} && git status": 2,
            f"git status && {merge}": 2,
            f"{merge} | tail -n 5": 2,
            f"{add}\n{merge}": 2,
            "git status && git diff": 0,
            "grep -n 'git add' tests/test_demo.py": 0,
            "grep -n worktree tests/merge_base.py": 0,
        }
        for command, code in cases.items():
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command)
                self.assertEqual(result.returncode, code, result.stdout + result.stderr)
                if code == 0:
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")

    def test_rejection_shows_a_usable_form_of_each_commit_command(self):
        scripts = f"python3 -I {self.ws}/.herdr-tracks/app/use"
        message = self.box / "i7-commit-msg.txt"
        cases = {
            f"git -C {self.other} add tests/test_demo.py": r"git add\s+[!-~]",
            f'{scripts}/commit_tdd.py --worktree "$dir" --message-file {message}':
                r"commit_tdd\.py\s+(?=.*--worktree[ =][!-~])(?=.*--message-file[ =][!-~])",
            f'{scripts}/merge_base.py --worktree "$dir"': r"merge_base\.py\s+--worktree[ =][!-~]",
        }
        for command, form in cases.items():
            with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                result = self.guard("builder", command)
                self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
                self.assertRegex(result.stderr, form)

    def test_unparseable_ordinary_command_is_audited_as_rejected(self):
        command = "ls 'tests"
        result = self.guard("builder", command)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        audit = self.box / "approvals-7.jsonl"
        self.assertTrue(audit.is_file(), "missing approvals-7.jsonl")
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual([(entry["action"], entry["target"]) for entry in entries], [("rejected", command)])

    def test_unclosed_quote_records_one_rejection(self):
        command = "git add 'tests/test_demo.py"
        result = self.guard("builder", command)
        self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
        audit = self.box / "approvals-7.jsonl"
        self.assertTrue(audit.is_file(), "missing approvals-7.jsonl")
        entries = [json.loads(line) for line in audit.read_text().splitlines()]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["action"], "rejected")
        self.assertEqual(entries[0]["target"], command)
        self.assertTrue(entries[0]["basis"])
        self.assertRegex(result.stderr, r"git add\s+\S")
