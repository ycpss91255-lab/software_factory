import json
import os
from pathlib import Path
import subprocess
import sys
import unittest

import _paths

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

    def guard(self, role, command):
        env = dict(PATH=os.defpath, HERDR_TRACKS_AGENT="1", HERDR_TRACKS_ROLE=role,
                   HERDR_TRACKS_WS=str(self.ws), HERDR_TRACKS_WORKTREE=str(self.wt),
                   HERDR_TRACKS_ISSUE="7", HERDR_TRACKS_BOX=str(self.box), HERDR_TRACKS_REPO="o/r")
        payload = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.wt),
                       tool_input={"command": command})
        return subprocess.run([sys.executable, "-I", str(GUARD)], input=json.dumps(payload), text=True,
                              capture_output=True, cwd=self.wt, env=env)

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
            direct = f"python3 -I {script} --worktree {target}"
            for command in (direct, f"bash -c '{direct}'", f"sh -c '{direct}'"):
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

    def test_merge_base_in_nested_shells_is_judged_by_the_worktree_it_reaches(self):
        script = f"python3 -I {self.ws}/.herdr-tracks/app/use/merge_base.py --worktree"
        for target, expected in ((self.wt, 0), (self.other, 2)):
            for command in (f"bash -lc '{script} {target}'", f"bash -c \"sh -c '{script} {target}'\""):
                with self.subTest(command=command.replace(str(self.ws), "<ws>")):
                    result = self.guard("builder", command)
                    self.assertEqual(result.returncode, expected, result.stdout + result.stderr)
                    if expected:
                        self.assertTrue(result.stderr.strip())

    def test_shell_wrapped_commits_targeting_another_worktree_are_denied(self):
        script = self.ws / ".herdr-tracks/app/use/commit_tdd.py"
        message = self.box / "i7-commit-msg.txt"
        for shell in ("bash", "sh"):
            self.assert_denied(
                f"{shell} -c 'python3 -I {script} --worktree {self.other} --message-file {message}'",
                f"{shell} -c 'true && GIT_DIR={self.common}/worktrees/other git add README.md'",
            )

    def test_shell_wrappers_are_judged_by_the_worktree_they_reach(self):
        script = (f"python3 -I {self.ws}/.herdr-tracks/app/use/commit_tdd.py"
                  f" --message-file {self.box}/i7-commit-msg.txt --worktree")
        self.assert_denied(
            f"bash -lc '{script} {self.other}'",
            f"bash -c \"sh -c '{script} {self.other}'\"",
        )
        for role in ("builder", "test_writer"):
            for command in (f"bash -c '{script} {self.wt}'", f"sh -c '{script} {self.wt}'",
                            "bash -c 'true && git add tests/test_demo.py'"):
                with self.subTest(role=role, command=command):
                    result = self.guard(role, command)
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(json.loads(result.stdout)["hookSpecificOutput"]["permissionDecision"], "allow")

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
